# fastform dry-run tool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `tools/dryrun.py` — run the full fastform pipeline except the send, and print the request `fire` would POST with the live Cookie header redacted.

**Architecture:** A single self-contained script that sequences the existing pipeline modules (`cookies`, `parse`, `match`, `compile`, `transport`) exactly as `fire` does up to — but never including — `conn.send`. Two pure helpers (`redact_cookie`, `render_request`) carry all the tested logic; `main` is thin orchestration mirroring `fire.main`.

**Tech Stack:** Python 3.11+ stdlib only, `unittest`.

**Design spec:** `docs/superpowers/specs/2026-08-06-fastform-dryrun-design.md`

## Global Constraints

- **Python 3.11+, stdlib only.** No third-party packages, in `fastform/` or `tools/`.
- **Tests use `unittest`, not pytest.** Run: `python3 -m unittest discover -s tests -v`.
- **No network in any test.** Every test in this plan runs offline against committed fixtures or in-memory objects.
- **`dryrun` never sends.** There must be no `conn.send`, no POST, and no retry anywhere in `tools/dryrun.py`. The only module that sends is `fastform/fire.py`, which this plan does not modify.
- **The live `Cookie` header value is the only redaction, and it must never be printed.** Everything else in the request (body, `token`, `tag`, other headers) is printed verbatim.
- **Do not modify `fastform/`.** `dryrun` reuses `fire.ExitCode` and `fire.load_profile` via read-only import; it changes no existing file.

---

## File Structure

- **Create:** `tools/dryrun.py` — the dry-run entrypoint. Bootstraps `sys.path` so `import fastform` works when run as a script, then defines `redact_cookie`, `render_request`, and `main`.
- **Create:** `tests/test_dryrun.py` — unit tests for the two pure helpers plus one offline pipeline-wiring test.

Note on running as a script: `python3 tools/dryrun.py` puts `tools/` (not the repo root) on `sys.path`, so the module inserts the repo root before importing `fastform`. The test file imports the module by adding `tools/` to `sys.path`; no `tools/__init__.py` is created (keeps `tools/` a plain scripts directory, matching how the tool is invoked).

---

### Task 1: Module skeleton and `redact_cookie`

**Files:**
- Create: `tools/dryrun.py`
- Test: `tests/test_dryrun.py`

**Interfaces:**
- Consumes: nothing (leaf function).
- Produces: `redact_cookie(header_value: str) -> str` — a redaction string reporting the cookie count, never the value. Used by `render_request` (Task 2).

- [ ] **Step 1: Write the failing test**

Create `tests/test_dryrun.py`:

```python
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dryrun  # noqa: E402


class TestRedactCookie(unittest.TestCase):
    def test_counts_semicolon_separated_pairs(self):
        self.assertEqual(
            dryrun.redact_cookie("SID=a; HSID=b; SSID=c"),
            "<live session — 3 cookies, hidden>",
        )

    def test_hides_the_value(self):
        out = dryrun.redact_cookie("SID=super-secret-value")
        self.assertNotIn("super-secret-value", out)

    def test_single_cookie(self):
        self.assertEqual(
            dryrun.redact_cookie("SID=only"),
            "<live session — 1 cookies, hidden>",
        )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_dryrun -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'dryrun'` (the file does not exist yet).

- [ ] **Step 3: Write minimal implementation**

Create `tools/dryrun.py`:

```python
"""Build the request `fire` would POST, print it, and send nothing.

Runs the full pipeline except the send: resolve the Chrome profile, read live
cookies, GET the form, parse, match, compile — then render the request with the
live Cookie header redacted. There is deliberately no `conn.send` in this file;
the only module that sends is `fastform/fire.py`, which this tool does not touch.
"""

import argparse
import sys
import urllib.parse
from pathlib import Path

# Running as `python3 tools/dryrun.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402


def redact_cookie(header_value: str) -> str:
    """Replace a live Cookie header with a count — never the value.

    The Cookie header is the one live secret in the request; printing it would
    write the Google session into terminal scrollback and any captured logs.
    """
    count = len([c for c in header_value.split(";") if c.strip()])
    return f"<live session — {count} cookies, hidden>"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m unittest tests.test_dryrun -v`
Expected: PASS (3 tests).

Note: "1 cookies" is intentionally not pluralized — a real header always carries many, and grammar handling would be gold-plating.

- [ ] **Step 5: Commit**

```bash
git add tools/dryrun.py tests/test_dryrun.py
git commit -m "feat(dryrun): module skeleton and Cookie redaction"
```

---

### Task 2: `render_request`

**Files:**
- Modify: `tools/dryrun.py`
- Test: `tests/test_dryrun.py`

**Interfaces:**
- Consumes: `redact_cookie` (Task 1); `compile_mod.RequestBlob` (fields `path: str`, `body: str`, `headers: dict[str, str]`).
- Produces: `render_request(blob: compile_mod.RequestBlob) -> str` — the printable request block (POST line, headers with Cookie redacted, body). Used by `main` (Task 3).

- [ ] **Step 1: Write the failing test**

Add to `tests/test_dryrun.py`:

```python
from fastform import compile as compile_mod  # noqa: E402


class TestRenderRequest(unittest.TestCase):
    def _blob(self):
        return compile_mod.RequestBlob(
            host="docs.google.com",
            path="/forms/d/e/ABC/formResponse",
            body="entry.1=Alice&token=TOK&tag=TAG",
            headers={
                "Cookie": "SID=super-secret; HSID=b",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )

    def test_redacts_cookie_value(self):
        out = dryrun.render_request(self._blob())
        self.assertNotIn("super-secret", out)
        self.assertIn("<live session — 2 cookies, hidden>", out)

    def test_shows_post_line_and_body(self):
        out = dryrun.render_request(self._blob())
        self.assertIn("POST /forms/d/e/ABC/formResponse", out)
        self.assertIn("entry.1=Alice&token=TOK&tag=TAG", out)

    def test_non_cookie_headers_shown_verbatim(self):
        out = dryrun.render_request(self._blob())
        self.assertIn("Content-Type: application/x-www-form-urlencoded", out)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_dryrun.TestRenderRequest -v`
Expected: FAIL — `AttributeError: module 'dryrun' has no attribute 'render_request'`.

- [ ] **Step 3: Write minimal implementation**

Add to `tools/dryrun.py` (after `redact_cookie`):

```python
def render_request(blob: compile_mod.RequestBlob) -> str:
    """The request `fire` would POST, rendered for reading, Cookie redacted."""
    lines = [f"POST {blob.path}"]
    for name, value in blob.headers.items():
        shown = redact_cookie(value) if name == "Cookie" else value
        lines.append(f"  {name}: {shown}")
    lines.append("")
    lines.append(f"body ({len(blob.body.encode('utf-8'))} bytes):")
    lines.append(f"  {blob.body}")
    return "\n".join(lines)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python3 -m unittest tests.test_dryrun -v`
Expected: PASS (6 tests total).

- [ ] **Step 5: Commit**

```bash
git add tools/dryrun.py tests/test_dryrun.py
git commit -m "feat(dryrun): render the request block with Cookie redacted"
```

---

### Task 3: `main` orchestration and offline pipeline-wiring test

**Files:**
- Modify: `tools/dryrun.py`
- Test: `tests/test_dryrun.py`

**Interfaces:**
- Consumes: `render_request` (Task 2); `load_profile`/`ExitCode` from `fastform.fire`; `cookies.cookie_header_from_chrome`, `cookies.resolve_accounts`, `cookies.ChromeCookieError`; `WarmConnection`; `parse.requires_sign_in`, `parse.signed_in_email`, `parse.parse`, `parse.NotParseable`; `match.fill`, `match.load_bank`; `compile_mod.build`, `compile_mod.MissingToken`.
- Produces: `main(argv=None) -> int` — the CLI entrypoint.

**Exit codes** (subset of `fire.ExitCode`, all pre-send): `0` request built and ready; `2` not parseable / `MissingToken`; `4` signed out; `6` gaps or blockers; `7` no profile, unreadable cookies, or the form could not be fetched. Never emits `1`/`3`/`5` (send-result codes). The network-error → `7` mapping fills a gap the spec left implicit: a failed GET is a precondition failure, in the same bucket as unreadable cookies, and `7` keeps the codes within the spec's declared set.

- [ ] **Step 1: Write the failing test (offline pipeline wiring)**

Add to `tests/test_dryrun.py`:

```python
from fastform import match, parse  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class TestRenderFromRealPipeline(unittest.TestCase):
    """Drive a committed viewform fixture through parse -> match -> compile ->
    render, offline, and prove the wiring redacts the cookie."""

    def test_fixture_through_pipeline_is_redacted(self):
        html = (FIXTURES / "f3-viewform.html").read_bytes()
        url = "https://docs.google.com/forms/d/e/TESTID/viewform"
        spec = parse.parse(html, url)
        filled = match.fill(spec, match.load_bank())
        blob = compile_mod.build(spec, filled, "SID=super-secret-value")
        out = dryrun.render_request(blob)
        self.assertNotIn("super-secret-value", out)
        self.assertIn("POST /forms/d/e/TESTID/formResponse", out)
```

- [ ] **Step 2: Run test to verify it passes**

Run: `python3 -m unittest tests.test_dryrun.TestRenderFromRealPipeline -v`
Expected: PASS. `render_request` already exists (Task 2) and every stage is already implemented, so this test verifies the offline wiring, not new code. (If `f3-viewform.html` does not parse, use `f1-viewform.html` or `f4-viewform.html` — all three carry `token`/`tag`.)

- [ ] **Step 3: Write the `main` implementation**

Add to `tools/dryrun.py` (after `render_request`):

```python
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/dryrun.py",
        description="Build the request fire would POST and print it, sending nothing.",
    )
    ap.add_argument("--url", required=True)
    ap.add_argument(
        "--profile", help="Chrome profile name; overrides config/profile.toml"
    )
    ap.add_argument(
        "--force", action="store_true", help="preview even if required answers are missing"
    )
    args = ap.parse_args(argv)

    # Resolve the profile first, exactly as fire does — the preview is only
    # meaningful for the account that would actually submit.
    profile = args.profile or load_profile()
    if not profile:
        print("NO PROFILE SET. Choose which Chrome account submits, then set")
        print("  [chrome] profile = \"...\"  in config/profile.toml (or pass --profile).")
        try:
            print("\nAvailable profiles:")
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
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        path = parts.path + ("?" + parts.query if parts.query else "")
        page = conn.get(path, cookie)
    except OSError as exc:
        print(f"NETWORK ERROR: {exc}")
        print("Could not fetch the form to preview it.")
        return int(ExitCode.CONFIG)
    finally:
        conn.close()

    # Auth check before parsing: a sign-in-required form serves HTTP 200 with
    # the whole structure while signed out, so parsing proves nothing about auth.
    if parse.requires_sign_in(page.body):
        print(f"AUTH FAIL: the form loaded signed out for profile {profile!r}.")
        return int(ExitCode.AUTH)

    email = parse.signed_in_email(page.body)

    try:
        spec = parse.parse(page.body, args.url)
    except parse.NotParseable as exc:
        print(f"NOT PARSEABLE: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    filled = match.fill(spec, match.load_bank())

    if filled.blockers:
        print(f"BLOCKED: {len(filled.blockers)} question(s) the direct POST cannot fill:")
        for question in filled.blockers:
            print(f"  type={question.type}  {question.text}")
        return int(ExitCode.GAPS)

    if filled.gaps and not args.force:
        print(f"GAPS: {len(filled.gaps)} required question(s) unmatched:")
        for question in filled.gaps:
            print(f"  entry.{question.entry_id}  {question.text}")
        print("\nAdd them to config/answers.toml, or re-run with --force.")
        return int(ExitCode.GAPS)

    try:
        blob = compile_mod.build(spec, filled, cookie, email=email)
    except compile_mod.MissingToken as exc:
        print(f"CANNOT BUILD REQUEST: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    print(f"form       {spec.form_id}")
    print(f"account    {email or '(none detected)'}")
    print(
        f"questions  {len(spec.questions)} total · {len(filled.pairs)} matched · "
        f"{len(filled.gaps)} gaps · {len(filled.blockers)} blockers · "
        f"confidence {filled.confidence:.2f}"
    )
    print()
    print(render_request(blob))
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the full suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: PASS — all pre-existing tests plus the 7 new `test_dryrun` tests.

- [ ] **Step 5: Manual smoke check (no network assertion)**

Run: `python3 tools/dryrun.py --help`
Expected: argparse usage text prints, listing `--url`, `--profile`, `--force`. This confirms the script imports `fastform` correctly under script invocation (the `sys.path` bootstrap works).

Optional operator check (requires a real form + a configured profile, so it is not part of CI): `python3 tools/dryrun.py --url <viewform-url>` prints the `form`/`account`/`questions` summary and the redacted request block, and exits `0`.

- [ ] **Step 6: Commit**

```bash
git add tools/dryrun.py tests/test_dryrun.py
git commit -m "feat(dryrun): pipeline orchestration and offline wiring test"
```

---

## Notes for the executor

- `main` is intentionally not covered by an automated test: every stage it calls is already tested in its own module, and the network-touching stages (`cookies`, `WarmConnection`) cannot be exercised offline without mocking that the design spec deemed unnecessary. Step 5's `--help` smoke plus the offline wiring test (Task 3, Step 1) are the automated/verifiable coverage; a live run is an operator step.
- `main` closely mirrors `fastform/fire.py`'s pre-send sequence by design — matching its structure and messages is intended, not accidental duplication to refactor away. The difference is the tail: `dryrun` renders instead of calling `conn.send`.
