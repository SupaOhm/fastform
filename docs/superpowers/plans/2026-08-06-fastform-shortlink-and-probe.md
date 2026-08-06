# forms.gle resolution + rate-limit probe — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (or subagent-driven-development) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Accept `forms.gle` short links everywhere a viewform URL is accepted, and add a GET-only rate-limit probe (E8) that measures whether Google throttles `race`'s poll interval.

**Architecture:** One new edge module `fastform/resolve.py` (bounded, unauthenticated redirect-follow, network kept out of `parse`), wired into all four entrypoints. One new tool `tools/probe.py`, structured like `tools/calibrate.py`, that polls GET-only on one warm connection and reports throttle signals. No change to the send path.

**Tech Stack:** Python 3.11+ stdlib only (`http.client`, `urllib.parse`, `argparse`, `statistics`), `unittest`.

## Global Constraints

- **Stdlib only** — no third-party packages anywhere in `fastform/` or `tools/`.
- **Python 3.11+** (developed on 3.14); tests use `unittest`, not pytest.
- **No network in any test** — inject connection/clock seams; use fakes.
- **`fire` stays single-shot** — exactly one `conn.send`, no retry. This plan adds no send calls anywhere. `race`'s send guards are untouched.
- **The probe only ever GETs** — it must never build or send a POST. Zero rows appended, so no `--yes` gate.
- **Resolution triggers only on `netloc == "forms.gle"`** — every other URL is returned unchanged with no network call.

---

### Task 1: `fastform/resolve.py` — short-link resolution

**Files:**
- Create: `fastform/resolve.py`
- Test: `tests/test_resolve.py`

**Interfaces:**
- Produces:
  - `ResolveError(Exception)`
  - `resolve_short_link(url: str, *, connection_factory=_default_factory) -> str`
  - `resolve_and_report(url: str, *, print_fn=print, connection_factory=_default_factory) -> str`
- Consumes: `fastform.cookies.USER_AGENT` (existing module constant).

- [ ] **Step 1: Write the failing test**

Create `tests/test_resolve.py`:

```python
import unittest

from fastform import resolve


class FakeResp:
    def __init__(self, status, location=None, body=b""):
        self.status = status
        self._location = location
        self._body = body

    def read(self):
        return self._body

    def getheader(self, name):
        return self._location if name == "Location" else None


class FakeConn:
    """One scripted response; records the request made."""

    def __init__(self, resp, log):
        self.resp = resp
        self.log = log

    def request(self, method, path, headers=None):
        self.log.append((method, path))

    def getresponse(self):
        return self.resp

    def close(self):
        pass


def factory_from(responses):
    """A connection_factory that hands out one FakeConn per hop, in order."""
    log = []
    it = iter(responses)

    def factory(host):
        return FakeConn(next(it), log)

    factory.log = log
    return factory


DOCS = "https://docs.google.com/forms/d/e/ID/viewform"


class TestResolveShortLink(unittest.TestCase):
    def test_non_short_link_unchanged_and_no_network(self):
        def boom(host):
            raise AssertionError("must not open a connection for a full URL")

        self.assertEqual(
            resolve.resolve_short_link(DOCS, connection_factory=boom), DOCS
        )

    def test_single_hop_resolves(self):
        f = factory_from([FakeResp(302, location=DOCS)])
        out = resolve.resolve_short_link(
            "https://forms.gle/abcd", connection_factory=f
        )
        self.assertEqual(out, DOCS)
        self.assertEqual(f.log, [("GET", "/abcd")])

    def test_relative_location_is_joined(self):
        # A redirect Location relative to forms.gle stays on forms.gle, then a
        # second hop reaches docs. Exercises urljoin.
        f = factory_from([
            FakeResp(302, location="/xy"),
            FakeResp(302, location=DOCS),
        ])
        self.assertEqual(
            resolve.resolve_short_link(
                "https://forms.gle/abcd", connection_factory=f
            ),
            DOCS,
        )

    def test_non_forms_destination_raises(self):
        f = factory_from([FakeResp(302, location="https://evil.example.com/x")])
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_short_link(
                "https://forms.gle/abcd", connection_factory=f
            )

    def test_non_redirect_raises(self):
        f = factory_from([FakeResp(404)])
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_short_link(
                "https://forms.gle/dead", connection_factory=f
            )

    def test_hop_budget_exhausted_raises(self):
        f = factory_from([FakeResp(302, location="/loop")] * 10)
        with self.assertRaises(resolve.ResolveError):
            resolve.resolve_short_link(
                "https://forms.gle/loop", connection_factory=f
            )


class TestResolveAndReport(unittest.TestCase):
    def test_prints_when_changed(self):
        f = factory_from([FakeResp(302, location=DOCS)])
        printed = []
        out = resolve.resolve_and_report(
            "https://forms.gle/abcd",
            print_fn=printed.append,
            connection_factory=f,
        )
        self.assertEqual(out, DOCS)
        self.assertEqual(len(printed), 1)
        self.assertIn("resolved", printed[0])
        self.assertIn(DOCS, printed[0])

    def test_silent_when_unchanged(self):
        printed = []
        out = resolve.resolve_and_report(
            DOCS, print_fn=printed.append, connection_factory=lambda h: None
        )
        self.assertEqual(out, DOCS)
        self.assertEqual(printed, [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_resolve -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'fastform.resolve'`.

- [ ] **Step 3: Write the implementation**

Create `fastform/resolve.py`:

```python
"""Expand a forms.gle short link to its full viewform URL.

Google hands out forms.gle short links by default; the rest of the pipeline
needs the full docs.google.com viewform URL. This follows the redirect chain
once, at the edge — bounded and unauthenticated — so parse.py keeps making no
network calls.
"""

import http.client
from urllib.parse import urljoin, urlsplit

from fastform.cookies import USER_AGENT

SHORT_HOST = "forms.gle"
MAX_HOPS = 4
REDIRECTS = (301, 302, 303, 307, 308)


class ResolveError(Exception):
    """A forms.gle link did not resolve to a Google Forms URL."""


def _default_factory(host: str):
    return http.client.HTTPSConnection(host, timeout=10.0)


def _is_forms_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.netloc == "docs.google.com" and "/forms/" in parts.path


def resolve_short_link(url: str, *, connection_factory=_default_factory) -> str:
    """Expand a forms.gle short link; return any other URL unchanged.

    Follows up to MAX_HOPS redirects, unauthenticated, and returns the first
    redirect target that is a docs.google.com Forms URL. Raises ResolveError if
    the link does not reach one within the budget, returns a non-redirect, or
    points at a non-Forms host.
    """
    if urlsplit(url).netloc != SHORT_HOST:
        return url

    current = url
    for _ in range(MAX_HOPS):
        parts = urlsplit(current)
        path = parts.path + ("?" + parts.query if parts.query else "")
        conn = connection_factory(parts.netloc)
        try:
            conn.request("GET", path or "/", headers={"User-Agent": USER_AGENT})
            resp = conn.getresponse()
            resp.read()  # drain so the socket is clean before close
            status = resp.status
            location = resp.getheader("Location")
        finally:
            conn.close()

        if status not in REDIRECTS:
            raise ResolveError(
                f"{url} did not redirect (got HTTP {status}) — dead or not a form"
            )
        if not location:
            raise ResolveError(f"{url} redirected with no Location header")
        current = urljoin(current, location)
        if _is_forms_url(current):
            return current

    raise ResolveError(f"{url} did not reach a Forms URL within {MAX_HOPS} hops")


def resolve_and_report(url: str, *, print_fn=print, connection_factory=_default_factory) -> str:
    """resolve_short_link, printing one line when the URL actually changed."""
    resolved = resolve_short_link(url, connection_factory=connection_factory)
    if resolved != url:
        print_fn(f"resolved  {url} -> {resolved}")
    return resolved
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m unittest tests.test_resolve -v`
Expected: PASS (8 tests).

- [ ] **Step 5: Commit**

```bash
git add fastform/resolve.py tests/test_resolve.py
git commit -m "feat(resolve): expand forms.gle short links to full viewform URLs"
```

---

### Task 2: Wire resolution into all four entrypoints

**Files:**
- Modify: `fastform/fire.py`, `fastform/race.py`, `tools/dryrun.py`, `tools/calibrate.py`
- Test: `tests/test_resolve_wiring.py` (create)

**Interfaces:**
- Consumes: `fastform.resolve.resolve_and_report`, `fastform.resolve.ResolveError`.

Each entrypoint gains, immediately after `args = ap.parse_args(argv)`, a resolve
step that expands the URL, prints the resolved line, and on `ResolveError` prints
the reason and returns the entrypoint's bad-URL exit code:

- `fire` / `dryrun`: `ExitCode.NOT_PARSEABLE`
- `race` / `calibrate`: `ExitCode.CONFIG`

- [ ] **Step 1: Write the failing test**

Create `tests/test_resolve_wiring.py`:

```python
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from fastform import fire, race, resolve  # noqa: E402
import dryrun  # noqa: E402
import calibrate  # noqa: E402


class TestResolveErrorExitCodes(unittest.TestCase):
    """A ResolveError must map to each entrypoint's bad-URL exit code, and
    nothing downstream (profile, cookies, network) may run."""

    def _run(self, main, argv):
        buf = io.StringIO()
        with mock.patch.object(
            resolve, "resolve_and_report", side_effect=resolve.ResolveError("nope")
        ), contextlib.redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_fire(self):
        code, _ = self._run(fire.main, ["-u", "https://forms.gle/x", "--no-browser"])
        self.assertEqual(code, int(fire.ExitCode.NOT_PARSEABLE))

    def test_dryrun(self):
        code, _ = self._run(dryrun.main, ["-u", "https://forms.gle/x"])
        self.assertEqual(code, int(fire.ExitCode.NOT_PARSEABLE))

    def test_race(self):
        code, _ = self._run(race.main, ["-u", "https://forms.gle/x", "-t", "23:59:59"])
        self.assertEqual(code, int(fire.ExitCode.CONFIG))

    def test_calibrate(self):
        code, _ = self._run(
            calibrate.main, ["-u", "https://forms.gle/x", "-n", "1", "--yes"]
        )
        self.assertEqual(code, int(fire.ExitCode.CONFIG))


if __name__ == "__main__":
    unittest.main()
```

Note: mocking `resolve.resolve_and_report` on the `resolve` module works only if
each entrypoint calls it as `resolve.resolve_and_report(...)` (attribute lookup
at call time), not via `from fastform.resolve import resolve_and_report`. Import
the module, call through it.

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_resolve_wiring -v`
Expected: FAIL — entrypoints do not import `resolve` yet (AttributeError / the
URL is passed through unresolved and the calls proceed to profile logic).

- [ ] **Step 3: Wire `fire.py`**

Add to the imports block (near the other `from fastform import ...`):

```python
from fastform import resolve
```

Immediately after `args = ap.parse_args(argv)` in `main`, before the profile block:

```python
    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.NOT_PARSEABLE)
```

- [ ] **Step 4: Wire `race.py`**

Add `resolve` to the `from fastform import ...` imports. After
`args = ap.parse_args(argv)`, before the profile block:

```python
    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.CONFIG)
```

- [ ] **Step 5: Wire `dryrun.py`**

Add to the imports block (after the other `from fastform import ...`):

```python
from fastform import resolve  # noqa: E402
```

After `args = ap.parse_args(argv)`, before the profile block:

```python
    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.NOT_PARSEABLE)
```

- [ ] **Step 6: Wire `calibrate.py`**

Add `from fastform import resolve  # noqa: E402` to the imports. After
`args = ap.parse_args(argv)` and BEFORE the `--yes` gate (so the row-count
message prints the real target):

```python
    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.CONFIG)
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_resolve_wiring -v`
Expected: PASS (4 tests).

- [ ] **Step 8: Commit**

```bash
git add fastform/fire.py fastform/race.py tools/dryrun.py tools/calibrate.py tests/test_resolve_wiring.py
git commit -m "feat: accept forms.gle links in fire, race, dryrun, calibrate"
```

---

### Task 3: `tools/probe.py` — pure throttle/report logic

**Files:**
- Create: `tools/probe.py`
- Test: `tests/test_probe.py`

**Interfaces:**
- Produces:
  - `throttle_kind(status, location, body, elapsed_ms, running_median, sample_count) -> str` (`"hard"`, `"soft"`, or `""`)
  - `percentiles(values) -> dict` (`{"p50","p95","max"}`)
  - `status_histogram(samples) -> dict[int, int]`
  - `verdict(hard, soft, first_hard_ms, interval, duration) -> str`
  - `render_report(url, account, samples, interval, duration) -> str`
  - `Sample` (dataclass: `index, elapsed_ms, status, location, kind`)

- [ ] **Step 1: Write the failing test**

Create `tests/test_probe.py`:

```python
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import probe  # noqa: E402


class TestThrottleKind(unittest.TestCase):
    def test_429_and_403_are_hard(self):
        self.assertEqual(probe.throttle_kind(429, None, b"", 100, 100, 10), "hard")
        self.assertEqual(probe.throttle_kind(403, None, b"", 100, 100, 10), "hard")

    def test_sorry_redirect_is_hard(self):
        self.assertEqual(
            probe.throttle_kind(302, "https://www.google.com/sorry/index", b"", 100, 100, 10),
            "hard",
        )

    def test_body_marker_is_hard(self):
        self.assertEqual(
            probe.throttle_kind(200, None, b"...unusual traffic...", 100, 100, 10),
            "hard",
        )

    def test_latency_spike_is_soft_after_warmup(self):
        # 400ms vs 100ms median, >=5 samples -> soft
        self.assertEqual(probe.throttle_kind(200, None, b"", 400, 100, 5), "soft")

    def test_no_spike_before_warmup(self):
        # same spike, but only 4 prior samples -> not flagged
        self.assertEqual(probe.throttle_kind(200, None, b"", 400, 100, 4), "")

    def test_within_3x_is_clean(self):
        self.assertEqual(probe.throttle_kind(200, None, b"", 250, 100, 10), "")

    def test_ordinary_ok_is_clean(self):
        self.assertEqual(probe.throttle_kind(200, None, b"", 100, 100, 10), "")


class TestPercentiles(unittest.TestCase):
    def test_median_and_max(self):
        p = probe.percentiles([10, 20, 30, 40, 50])
        self.assertEqual(p["p50"], 30)
        self.assertEqual(p["max"], 50)

    def test_empty_is_zero(self):
        self.assertEqual(probe.percentiles([]), {"p50": 0.0, "p95": 0.0, "max": 0.0})


class TestStatusHistogram(unittest.TestCase):
    def test_counts_by_status(self):
        samples = [
            probe.Sample(0, 100, 200, None, ""),
            probe.Sample(1, 100, 200, None, ""),
            probe.Sample(2, 100, 429, None, "hard"),
        ]
        self.assertEqual(probe.status_histogram(samples), {200: 2, 429: 1})


class TestVerdict(unittest.TestCase):
    def test_safe_when_clean(self):
        self.assertIn("SAFE", probe.verdict(0, 0, None, 0.25, 60))

    def test_soft_when_only_spikes(self):
        v = probe.verdict(0, 3, None, 0.25, 60)
        self.assertIn("SOFT", v)

    def test_throttled_when_hard(self):
        v = probe.verdict(2, 0, 48000.0, 0.25, 60)
        self.assertIn("THROTTLED", v)
        self.assertIn("48", v)  # ~48s to first hard signal


class TestRenderReport(unittest.TestCase):
    def test_contains_counts_and_verdict(self):
        samples = [probe.Sample(i, 100 + i, 200, None, "") for i in range(5)]
        out = probe.render_report(
            "https://docs.google.com/forms/d/e/ID/viewform", "Profile 5",
            samples, 0.25, 60,
        )
        self.assertIn("200", out)
        self.assertIn("SAFE", out)
        self.assertIn("Profile 5", out)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_probe -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'probe'`.

- [ ] **Step 3: Write the implementation**

Create `tools/probe.py`:

```python
"""Rate-limit probe (experiment E8): does Google throttle race's poll interval?

Fires GETs at race's interval on one warm connection and reports status codes,
latency percentiles, and throttle signals. It NEVER POSTs, so it appends zero
rows to any response sheet — unlike calibrate, it needs no --yes and is safe on
any form. Reuses the pipeline; does not modify fastform/.
"""

import argparse
import statistics
import sys
import urllib.parse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# Running as `python3 tools/probe.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import cookies, resolve  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402

REDIRECTS = (301, 302, 303, 307, 308)
SORRY_HOSTS = ("google.com", "www.google.com")
BODY_MARKERS = (b"/sorry/", b"unusual traffic")
SPIKE_FACTOR = 3
SPIKE_WARMUP = 5


@dataclass
class Sample:
    index: int
    elapsed_ms: float
    status: int
    location: str | None
    kind: str  # "hard", "soft", or ""


def throttle_kind(status, location, body, elapsed_ms, running_median, sample_count) -> str:
    """Classify one GET. Hard = Google pushing back; soft = latency spike."""
    if status in (429, 403):
        return "hard"
    if status in REDIRECTS and location:
        loc = urllib.parse.urlsplit(location)
        if loc.netloc in SORRY_HOSTS and loc.path.startswith("/sorry"):
            return "hard"
    if any(m in body for m in BODY_MARKERS):
        return "hard"
    if (
        sample_count >= SPIKE_WARMUP
        and running_median > 0
        and elapsed_ms > SPIKE_FACTOR * running_median
    ):
        return "soft"
    return ""


def _pct(sorted_values, pct):
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * (pct / 100)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def percentiles(values) -> dict:
    s = sorted(values)
    return {"p50": _pct(s, 50), "p95": _pct(s, 95), "max": s[-1] if s else 0.0}


def status_histogram(samples) -> dict:
    return dict(Counter(s.status for s in samples))


def verdict(hard, soft, first_hard_ms, interval, duration) -> str:
    if hard:
        secs = (first_hard_ms or 0) / 1000
        return (
            f"THROTTLED at {interval}s after ~{secs:.0f}s "
            f"({hard} hard signal(s)) — raise race --interval"
        )
    if soft:
        return f"SOFT — latency degraded ({soft} spike(s)), no hard throttle"
    return f"SAFE at {interval}s over {duration:.0f}s — race interval holds"


def render_report(url, account, samples, interval, duration) -> str:
    hist = status_histogram(samples)
    lat = percentiles([s.elapsed_ms for s in samples])
    hard = [s for s in samples if s.kind == "hard"]
    soft = [s for s in samples if s.kind == "soft"]
    first_hard_ms = ((hard[0].index + 1) * interval * 1000) if hard else None
    status_line = " · ".join(f"{code} x{n}" for code, n in sorted(hist.items()))
    lines = [
        f"probe: {len(samples)} GETs at {interval}s over {duration:.0f}s to",
        f"  {url}  (account {account!r})",
        "",
        f"status    {status_line}",
        f"latency   p50 {lat['p50']:.0f}ms · p95 {lat['p95']:.0f}ms · max {lat['max']:.0f}ms",
        f"throttle  {len(hard)} hard"
        + (f" (first at request #{hard[0].index + 1})" if hard else "")
        + f" · {len(soft)} latency-spike",
        f"verdict   {verdict(len(hard), len(soft), first_hard_ms, interval, duration)}",
    ]
    return "\n".join(lines)
```

Note: `first_hard_ms` in `render_report` is derived from the first hard sample's
position (`index * interval`), converting "which request" into "seconds into the
run" for the verdict. The `verdict` unit test passes that value directly.

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m unittest tests.test_probe -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/probe.py tests/test_probe.py
git commit -m "feat(probe): throttle detection, percentiles, and verdict for E8"
```

---

### Task 4: `tools/probe.py` — polling loop and CLI

**Files:**
- Modify: `tools/probe.py`
- Modify: `tests/test_probe.py`

**Interfaces:**
- Consumes: `Sample`, `throttle_kind` (Task 3), `WarmConnection`, `load_profile`, `cookies`, `resolve` (existing).
- Produces:
  - `probe_loop(get_fn, now_fn, sleep_fn, *, interval, duration) -> list[Sample]`
  - `main(argv=None) -> int`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_probe.py` (before the `if __name__` block):

```python
import contextlib  # noqa: E402
import io  # noqa: E402


class FakeResp:
    def __init__(self, status=200, location=None, body=b"", elapsed_ms=100.0):
        self.status = status
        self.location = location
        self.body = body
        self.elapsed_ms = elapsed_ms


class Clock:
    """Advances a fixed step each call; one now() call per loop iteration."""

    def __init__(self, step):
        self.t = 0.0
        self.step = step

    def now(self):
        t = self.t
        self.t += self.step
        return t


class TestProbeLoop(unittest.TestCase):
    def test_runs_until_duration_and_classifies(self):
        responses = iter([
            FakeResp(elapsed_ms=100),
            FakeResp(elapsed_ms=100),
            FakeResp(status=429, elapsed_ms=100),
        ])
        clock = Clock(step=1.0)
        slept = []
        samples = probe.probe_loop(
            lambda: next(responses),
            clock.now,
            slept.append,
            interval=0.25,
            duration=3.5,  # start=0; while-checks at 1,2,3 run, 4 breaks -> 3 iters
        )
        self.assertEqual([s.index for s in samples], [0, 1, 2])
        self.assertEqual(samples[2].kind, "hard")  # the 429
        self.assertEqual(slept, [0.25, 0.25, 0.25])

    def test_first_two_never_spike(self):
        # A huge latency on sample 1 cannot be a spike (no warm-up yet).
        responses = iter([FakeResp(elapsed_ms=9999), FakeResp(elapsed_ms=100)])
        clock = Clock(step=1.0)
        samples = probe.probe_loop(
            lambda: next(responses), clock.now, lambda _s: None,
            interval=0.25, duration=2.5,
        )
        self.assertEqual(samples[0].kind, "")


class TestCliHelp(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            probe.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--interval", "--duration", "--profile"):
            self.assertIn(flag, out)
        self.assertNotIn("--yes", out)  # GET-only: no confirmation gate exists
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_probe -v`
Expected: FAIL — `probe_loop` and `main` do not exist yet.

- [ ] **Step 3: Write the implementation**

Append to `tools/probe.py` (after `render_report`, before nothing else — put
`main` last):

```python
def probe_loop(get_fn, now_fn, sleep_fn, *, interval, duration) -> list:
    """Fire get_fn() every `interval`s for `duration`s; classify each response.

    get_fn() returns an object with .status, .location, .body, .elapsed_ms.
    The clock is injected (now_fn/sleep_fn) so tests drive it with no real time.
    The spike baseline is the running median of prior non-flagged latencies.
    """
    samples = []
    clean = []
    start = now_fn()
    index = 0
    while now_fn() - start < duration:
        resp = get_fn()
        median = statistics.median(clean) if clean else 0.0
        kind = throttle_kind(
            resp.status, resp.location, resp.body, resp.elapsed_ms, median, len(clean)
        )
        samples.append(Sample(index, resp.elapsed_ms, resp.status, resp.location, kind))
        if kind == "":
            clean.append(resp.elapsed_ms)
        index += 1
        sleep_fn(interval)
    return samples


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/probe.py",
        description="GET-only rate-limit probe (E8). Submits nothing; appends no rows.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-n", "--interval", type=float, default=0.25,
                    help="seconds between GETs (default 0.25, matches race)")
    ap.add_argument("-d", "--duration", type=float, default=60.0,
                    help="seconds to keep polling (default 60, matches race deadline)")
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    args = ap.parse_args(argv)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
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

    import time as time_mod

    parts = urllib.parse.urlsplit(args.url)
    path = parts.path + ("?" + parts.query if parts.query else "")
    print(f"probing {args.url}  ({args.duration:.0f}s at {args.interval}s, GET-only)...")
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        samples = probe_loop(
            lambda: conn.get(path, cookie),
            time_mod.monotonic,
            time_mod.sleep,
            interval=args.interval,
            duration=args.duration,
        )
    except OSError as exc:
        print(f"NETWORK ERROR: {exc}")
        return int(ExitCode.CONFIG)
    finally:
        conn.close()

    print()
    print(render_report(args.url, profile, samples, args.interval, args.duration))
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_probe -v`
Expected: PASS.

- [ ] **Step 5: Run the full suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: all green (existing + new resolve/probe tests).

- [ ] **Step 6: Commit**

```bash
git add tools/probe.py tests/test_probe.py
git commit -m "feat(probe): GET-only polling loop and CLI for E8"
```

---

### Task 5: Document forms.gle support and the probe in the README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Update the "Use" preamble on short links**

In `README.md`, the current line reads:

```
Pass the full `https://docs.google.com/forms/d/e/.../viewform` URL. Shortened
`forms.gle` links are not resolved yet.
```

Replace with:

```
Pass either the full `https://docs.google.com/forms/d/e/.../viewform` URL or a
shortened `https://forms.gle/…` link — short links are resolved automatically,
and the resolved target is printed before anything counts.
```

- [ ] **Step 2: Add a probe subsection after the Calibrate subsection**

Insert after the calibrate block (before `## Tests`):

```
**Probe — check whether Google throttles the race poll (GET-only, no rows):**

`race` polls with a GET every 0.25s. Before a real race, confirm that rate is
not throttled. `probe` fires GETs at the race interval on one warm connection
and reports status codes, latency, and any throttle signals. It **never POSTs**,
so it appends no rows and is safe on any form — no `--yes` needed:

```bash
python3 tools/probe.py -u <viewform-url> -n 0.25 -d 60
```

```
status    200 x240
latency   p50 631ms · p95 812ms · max 1290ms
throttle  0 hard · 0 latency-spike
verdict   SAFE at 0.25s over 60s — race interval holds
```

A `THROTTLED` verdict (HTTP 429/403 or a `google.com/sorry` interstitial) means
you should raise `race --interval`.
```

- [ ] **Step 3: Update the Status section**

In the "Not yet built" paragraph, remove the rate-limit probe (E8) from the
unbuilt list and add both new pieces to the built list. Change the built list to
include:

```
- **`probe`** — GET-only rate-limit check for the race interval (Phase 5, E8).
- **`forms.gle` links** — resolved automatically across all four entrypoints.
```

And change the "Not yet built" sentence to:

```
Not yet built: the rest of Phase 5's long-running experiments — connection
survival over hours (E9) and token/`fbzx` staleness when arming early (E6) —
and the full daemon with clipboard intake and a persistent hold state (Phase 7).
```

- [ ] **Step 4: Commit**

```bash
git add README.md
git commit -m "docs: README for forms.gle resolution and the E8 probe"
```

---

## Completion

After Task 5, use superpowers:finishing-a-development-branch: verify the full
suite (`python3 -m unittest discover -s tests -v`) is green, then present merge/
PR options.
