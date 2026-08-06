# fastform latency calibration tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `tools/calibrate.py` — measure real fire latency (warm connection vs cold socket) over N POSTs to a throwaway form, and report p50/p95/max plus the warm-up savings and a suggested send timeout. This is experiment E7 from the design spec.

**Architecture:** A `tools/` script (like `dryrun.py`) that reuses the pipeline (`cookies`, `parse`, `match`, `compile`, `transport`, `classify`). All reported numbers come from pure functions (`percentiles`, `summarize`, `render_report`) tested offline; the network sampling loop and `main` are not unit-tested (network), covered by a `--help` smoke and an offline test of the `--yes` safety gate.

**Tech Stack:** Python 3.11+ stdlib only (`statistics` not required — a small percentile helper is used), `unittest`.

**Design origin:** experiment E7 in `docs/superpowers/specs/2026-08-05-fastform-design.md` (lines 474–478). Decisions settled in brainstorming: measure **real POSTs** (accurate, creates rows), default **50 samples** each for warm and cold.

## Global Constraints

- **Python 3.11+, stdlib only.** No third-party packages.
- **Tests use `unittest`, not pytest.** Run: `python3 -m unittest discover -s tests -v`.
- **No network in any test.** Pure functions plus the offline `--yes`-gate test cover the logic; the sampling loop is verified only by a manual run.
- **It submits real rows.** Each POST appends a row (Google Forms has no dedupe). The tool therefore **requires `--yes`**; without it, it prints what it would do (including the row count) and exits `7` without touching the network. Point it only at a throwaway form.
- **Reuse the pipeline and `fire.ExitCode`** via read-only import; do not modify `fastform/`.
- **Runs as a script** (`python3 tools/calibrate.py`), so it needs the same `sys.path` bootstrap as `tools/dryrun.py`.

---

## File Structure

- **Create:** `tools/calibrate.py` — the calibration tool: `sys.path` bootstrap, imports, `percentiles`, `summarize`, `render_report`, `_one_sample`, `run_cold`, `main`.
- **Create:** `tests/test_calibrate.py` — unit tests for the pure functions and the offline `--yes` gate.

The test file imports the module by adding `tools/` to `sys.path` (same pattern as `tests/test_dryrun.py`); no `tools/__init__.py`.

---

### Task 1: Pure statistics functions

**Files:**
- Create: `tools/calibrate.py`
- Test: `tests/test_calibrate.py`

**Interfaces:**
- Consumes: `fastform.classify.Outcome`.
- Produces:
  - `percentiles(values: list[float]) -> dict` — keys `p50`, `p95`, `max` (linear-interpolation percentiles; `{0.0,0.0,0.0}`-safe on empty).
  - `summarize(samples: list) -> dict` — each sample is `(elapsed_ms, Outcome)` or `None` (a failed sample); returns `{n, recorded, p50, p95, max}` over the non-None samples.
  - `render_report(warm: dict, cold: dict) -> str` — the printable comparison.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_calibrate.py`:

```python
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import calibrate  # noqa: E402

from fastform.classify import Outcome  # noqa: E402


class TestPercentiles(unittest.TestCase):
    def test_median_and_max(self):
        p = calibrate.percentiles([10, 20, 30, 40, 50])
        self.assertEqual(p["p50"], 30)
        self.assertEqual(p["max"], 50)

    def test_interpolates(self):
        p = calibrate.percentiles([100, 200, 300, 400])
        self.assertEqual(p["p50"], 250)  # halfway between 200 and 300

    def test_empty_is_zero(self):
        self.assertEqual(calibrate.percentiles([]), {"p50": 0.0, "p95": 0.0, "max": 0.0})


class TestSummarize(unittest.TestCase):
    def test_counts_recorded_and_skips_none(self):
        samples = [
            (100.0, Outcome.RECORDED),
            (200.0, Outcome.RECORDED),
            (300.0, Outcome.REJECTED),
            None,
        ]
        s = calibrate.summarize(samples)
        self.assertEqual(s["n"], 3)          # None dropped
        self.assertEqual(s["recorded"], 2)
        self.assertEqual(s["p50"], 200.0)
        self.assertEqual(s["max"], 300.0)

    def test_all_failed(self):
        s = calibrate.summarize([None, None])
        self.assertEqual(s["n"], 0)
        self.assertEqual(s["recorded"], 0)
        self.assertEqual(s["p50"], 0.0)


class TestRenderReport(unittest.TestCase):
    def test_contains_both_rows_and_savings(self):
        warm = {"n": 50, "recorded": 50, "p50": 312.0, "p95": 480.0, "max": 890.0}
        cold = {"n": 50, "recorded": 50, "p50": 640.0, "p95": 920.0, "max": 1400.0}
        out = calibrate.render_report(warm, cold)
        self.assertIn("warm", out)
        self.assertIn("cold", out)
        self.assertIn("312", out)
        self.assertIn("640", out)
        self.assertIn("recorded 50/50", out)
        self.assertIn("328", out)  # 640 - 312 warm-up savings at p50


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_calibrate -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'calibrate'`.

- [ ] **Step 3: Write the implementation**

Create `tools/calibrate.py`:

```python
"""Measure real fire latency: warm connection vs cold socket (experiment E7).

Submits N POSTs each way to a throwaway form and reports p50/p95/max plus what
warming buys. Because every POST appends a row (Google Forms has no dedupe), the
tool refuses to run without --yes. Reuses the pipeline; does not modify fastform/.
"""

import argparse
import sys
import urllib.parse
from pathlib import Path

# Running as `python3 tools/calibrate.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse  # noqa: E402
from fastform.classify import Outcome, classify  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402


def _pct(sorted_values, pct):
    """Linear-interpolation percentile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * (pct / 100)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def percentiles(values) -> dict:
    """p50/p95/max of a list of latencies (ms). Zeroed on empty input."""
    s = sorted(values)
    return {"p50": _pct(s, 50), "p95": _pct(s, 95), "max": s[-1] if s else 0.0}


def summarize(samples) -> dict:
    """Fold a list of (elapsed_ms, Outcome)|None samples into report stats."""
    ok = [s for s in samples if s is not None]
    latencies = [ms for ms, _ in ok]
    recorded = sum(
        1 for _, o in ok if o in (Outcome.RECORDED, Outcome.ALREADY_RESPONDED)
    )
    return {"n": len(ok), "recorded": recorded, **percentiles(latencies)}


def render_report(warm: dict, cold: dict) -> str:
    """The warm-vs-cold comparison, with warm-up savings and a suggested timeout."""
    lines = [
        f"warm (n={warm['n']}):  p50 {warm['p50']:.0f}ms · p95 {warm['p95']:.0f}ms · "
        f"max {warm['max']:.0f}ms · recorded {warm['recorded']}/{warm['n']}",
        f"cold (n={cold['n']}):  p50 {cold['p50']:.0f}ms · p95 {cold['p95']:.0f}ms · "
        f"max {cold['max']:.0f}ms · recorded {cold['recorded']}/{cold['n']}",
    ]
    savings = cold["p50"] - warm["p50"]
    timeout_s = cold["p95"] * 1.5 / 1000
    lines.append(
        f"warm-up saves ~{savings:.0f}ms at p50 · "
        f"suggested timeout ~{timeout_s:.1f}s (cold p95 ×1.5)"
    )
    return "\n".join(lines)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_calibrate -v`
Expected: PASS (all `TestPercentiles`, `TestSummarize`, `TestRenderReport`).

- [ ] **Step 5: Commit**

```bash
git add tools/calibrate.py tests/test_calibrate.py
git commit -m "feat(calibrate): pure percentile, summarize, and report functions"
```

---

### Task 2: Sampling, `main`, and the `--yes` safety gate

**Files:**
- Modify: `tools/calibrate.py`
- Test: `tests/test_calibrate.py`

**Interfaces:**
- Consumes: everything above; `cookies`, `parse`, `match`, `compile_mod`, `classify`, `WarmConnection`, `load_profile`.
- Produces: `_one_sample(conn, cookie, url) -> (float, Outcome) | None`; `run_cold(netloc, cookie, url, n) -> list`; `main(argv=None) -> int`.

**Exit codes** (reuse `fire.ExitCode`): `0` after a completed run; `7` for the `--yes` refusal, no profile, or unreadable cookies.

- [ ] **Step 1: Write the failing test (offline `--yes` gate)**

Add to `tests/test_calibrate.py`:

```python
import contextlib  # noqa: E402
import io  # noqa: E402

from fastform.fire import ExitCode  # noqa: E402


class TestYesGate(unittest.TestCase):
    def test_without_yes_refuses_and_reports_row_count(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = calibrate.main(["-u", "https://x/viewform", "-n", "10"])
        self.assertEqual(code, int(ExitCode.CONFIG))
        self.assertIn("20 real rows", buf.getvalue())  # 10 warm + 10 cold


class TestCliHelp(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            calibrate.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--samples", "--profile", "--yes"):
            self.assertIn(flag, out)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_calibrate.TestYesGate tests.test_calibrate.TestCliHelp -v`
Expected: FAIL — `AttributeError: module 'calibrate' has no attribute 'main'`.

- [ ] **Step 3: Write the implementation**

Add to `tools/calibrate.py` (after `render_report`):

```python
def _one_sample(conn, cookie: str, url: str):
    """One GET->build->POST, returning (elapsed_ms, Outcome), or None on failure."""
    parts = urllib.parse.urlsplit(url)
    path = parts.path + ("?" + parts.query if parts.query else "")
    try:
        page = conn.get(path, cookie)
        spec = parse.parse(page.body, url)
        filled = match.fill(spec, match.load_bank())
        email = parse.signed_in_email(page.body)
        blob = compile_mod.build(spec, filled, cookie, email=email)
        result = conn.send(blob)
    except (OSError, parse.NotParseable, compile_mod.MissingToken):
        return None
    return (result.elapsed_ms, classify(result.status, result.location, result.body))


def run_cold(netloc: str, cookie: str, url: str, n: int) -> list:
    """N samples, each on a brand-new connection (cold-socket latency)."""
    samples = []
    for _ in range(n):
        conn = WarmConnection(netloc)
        try:
            conn.connect()
            samples.append(_one_sample(conn, cookie, url))
        except OSError:
            samples.append(None)
        finally:
            conn.close()
    return samples


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/calibrate.py",
        description="Measure warm-vs-cold fire latency. Submits 2xN real rows.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-n", "--samples", type=int, default=50)
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    ap.add_argument("--yes", action="store_true", help="required: confirm this submits 2xN real rows")
    args = ap.parse_args(argv)

    if not args.yes:
        print(f"This will submit {args.samples * 2} real rows "
              f"({args.samples} warm + {args.samples} cold) to:")
        print(f"  {args.url}")
        print("Point it only at a throwaway form. Re-run with --yes to proceed.")
        return int(ExitCode.CONFIG)

    profile = args.profile or load_profile()
    if not profile:
        print("NO PROFILE SET. Set [chrome] profile in config/profile.toml (or pass --profile).")
        try:
            for prof, email in cookies.resolve_accounts():
                print(f"  {prof.name:12} {email or '(not authenticated)'}")
        except cookies.ChromeCookieError as exc:
            print(f"  (could not list profiles: {exc})")
        return int(ExitCode.CONFIG)

    try:
        cookie = cookies.cookie_header_from_chrome(profile)
    except cookies.ChromeCookieError as exc:
        print(f"COOKIE ERROR: {exc}")
        return int(ExitCode.CONFIG)

    parts = urllib.parse.urlsplit(args.url)

    print(f"warm: {args.samples} samples on one connection...")
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        warm = summarize([_one_sample(conn, cookie, args.url) for _ in range(args.samples)])
    finally:
        conn.close()

    print(f"cold: {args.samples} samples on fresh connections...")
    cold = summarize(run_cold(parts.netloc, cookie, args.url, args.samples))

    print()
    print(render_report(warm, cold))
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the full suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: PASS — all pre-existing tests plus every `test_calibrate` test.

- [ ] **Step 5: Manual smoke check**

Run: `python3 tools/calibrate.py -u "<viewform-url>" -n 5`
Expected: prints "This will submit 10 real rows ... Re-run with --yes to proceed." and exits without sending (the gate).

Optional operator run (creates real rows on a throwaway form): `python3 tools/calibrate.py -u "<throwaway-url>" -n 20 --yes` prints the warm/cold report and exits `0`.

- [ ] **Step 6: Commit**

```bash
git add tools/calibrate.py tests/test_calibrate.py
git commit -m "feat(calibrate): sampling loop, report CLI, and --yes safety gate"
```

---

## Notes for the executor

- `_one_sample`, `run_cold`, and the sampling half of `main` are not unit-tested against the network — the pipeline stages they call are each covered in their own module tests, and the risk-bearing logic (percentiles, the report, the `--yes` gate) is tested offline. The gate test and `--help` prove the CLI wires up.
- The `--yes` gate is checked **before** any profile/cookie/network work, so accidentally omitting `--yes` can never submit a row — that is the point, and the offline test pins it.
- Do not add `--force`: `compile.build` builds from whatever answers matched regardless of gaps, and the report's `recorded X/n` already surfaces a mismatched answer bank.
