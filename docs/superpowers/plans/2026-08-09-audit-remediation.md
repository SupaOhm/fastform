# Audit Remediation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the repository audit's real risks — the untested network-POST control flow (duplicate-submission guard), the untested cookie-header assembly (wrong-account guard), one cross-platform bug, a non-green fresh checkout, and misleading docs — without changing runtime behavior except the one confirmed bug.

**Architecture:** Almost entirely additive tests plus documentation corrections. Exactly three production files change: `fastform/fire.py` (H1 browser gate — the only behavior change), `tools/scaffold.py` (L2 — behavior-neutral constant wiring), and one docstring in `fastform/cookies.py` (M4 — zero behavior). A shared offline test double (`tests/fakes.py`) lets `fire.main()` and `race._attempt()` be driven through every branch with no socket, no Chrome store, and no browser subprocess.

**Tech Stack:** Python 3.11+ (developed on 3.14), stdlib only, `unittest` (never pytest). Tests reuse the repo's existing patterns: local-value fakes, temp sqlite `Cookies` DBs, and real local `openssl` round-trips.

**Source spec:** `docs/superpowers/specs/2026-08-08-audit-remediation-design.md`
**Source audit:** `AUDIT.md`

## Global Constraints

- **Stdlib only** in `fastform/`. No third-party packages anywhere in the package.
- **Python 3.11+** (`tomllib`). Tests via `python3 -m unittest discover -s tests -v` from the repo root.
- **No network in any test.** No test opens a socket to Google, reads the real Chrome store, or calls the real Keychain. Connections are fakes or `127.0.0.1`; cookie material is temp-encrypted test values.
- **`fire` is single-shot:** exactly one `conn.send` on the happy path, zero on every early return, no retry path. This is the sole guard against a duplicate row.
- **Classify by structure/attributes, not user-facing strings.**
- **Only three production files may change:** `fastform/fire.py` (H1), `tools/scaffold.py` (L2), and the module docstring in `fastform/cookies.py` (M4, no executable-line change). Every other production file is byte-for-byte preserved. Confirm at the end via `git diff`.
- **`config/cookies.txt` / `config/answers.toml` / `config/profile.toml` are never committed** and never read by a test.
- **Repo root:** `/Users/supa/projects/active/fastform`. All paths below are relative to it.

## Ground-truth facts (verified against the code — use these exactly)

- `classify(200, None, resp-success.bin)` → `RECORDED`; `classify(400, None, resp-rejected.bin)` → `REJECTED`; `classify(200, None, resp-closed.bin)` → `CLOSED` (`tests/test_classify.py:16-27`).
- `fixtures/f3-viewform.html`: parseable, hidden `token=SYNTHTOKEN`/`tag=SYNTHTAG` present, **no** blocker-type questions, required entries `111,221,223,331`. Compiles to a POST blob.
- `fixtures/f4-viewform.html`: parseable, has a `TYPE_FILE_UPLOAD` (13) question → produces `filled.blockers`.
- `resolve.resolve_and_report` returns a `docs.google.com` viewform URL unchanged with **no** network call (`fastform/resolve.py:40`).
- `fire.main()` exit codes by branch: signed-out→`AUTH`, `NotParseable`→`NOT_PARSEABLE`, blockers→`GAPS`, gaps-without-`--force`→`GAPS`, `MissingToken`→`NOT_PARSEABLE`, any `OSError`→`UNDETERMINED`, RECORDED→`OK`, REJECTED→`REJECTED`, CLOSED→`CLOSED`.

## File structure

- **Modify** `tests/test_dryrun.py` — Task 1 (M1).
- **Create** `tests/fakes.py` — Task 2 (shared offline test double).
- **Modify** `tests/test_fire.py` — Task 2 (C1 + M2), Task 6 (H1).
- **Modify** `tests/test_race.py` — Task 3 (C2).
- **Modify** `tests/test_classify.py` — Task 4 (M5).
- **Modify** `tests/test_cookies.py` — Task 5 (H2 + keychain).
- **Modify** `fastform/fire.py` — Task 6 (H1, the only behavior change).
- **Modify** `CLAUDE.md`, `README.md`, `fastform/cookies.py` (docstring) — Task 7 (H3, M3, M4).
- **Modify** `tools/scaffold.py` — Task 8 (L2).
- **Modify** `tests/test_calibrate.py` — Task 9 (L4, optional).

---

### Task 1: Green fresh checkout (M1)

**Files:**
- Modify: `tests/test_dryrun.py:63-71`

**Interfaces:**
- Consumes: `fastform.match.fill`, `fastform.parse.parse`, `fastform.compile.build`, `dryrun.render_request`.
- Produces: nothing other tasks depend on.

- [ ] **Step 1: Reproduce the failure**

Run: `python3 -m unittest tests.test_dryrun -v`
Expected: `test_fixture_through_pipeline_is_redacted` ERRORs with `FileNotFoundError: ... config/answers.toml` (the file is gitignored; `match.load_bank()` reads it by default).

- [ ] **Step 2: Replace the real-config read with an in-test literal bank**

In `tests/test_dryrun.py`, change `test_fixture_through_pipeline_is_redacted` to pass a literal bank instead of `match.load_bank()`:

```python
    def test_fixture_through_pipeline_is_redacted(self):
        html = (FIXTURES / "f3-viewform.html").read_bytes()
        url = "https://docs.google.com/forms/d/e/TESTID/viewform"
        spec = parse.parse(html, url)
        bank = [{"match": ["What is your full name?"], "value": "Alice Example"}]
        filled = match.fill(spec, bank)
        blob = compile_mod.build(spec, filled, "SID=super-secret-value")
        out = dryrun.render_request(blob)
        self.assertNotIn("super-secret-value", out)
        self.assertIn("POST /forms/d/e/TESTID/formResponse", out)
```

- [ ] **Step 3: Run — expect PASS, and prove independence from the real config**

Run: `python3 -m unittest tests.test_dryrun -v` → PASS.
Run: `grep -rn "load_bank()" tests/` → returns nothing (no test reads the default answer-bank path).
Run: `python3 -m unittest discover -s tests` → all green (218 tests, 0 errors).

- [ ] **Step 4: Commit**

```bash
git add tests/test_dryrun.py
git commit -m "test: drive dryrun pipeline test from a literal bank (green fresh checkout)"
```

---

### Task 2: Test the real `fire.main()` control flow (C1 + M2)

**Files:**
- Create: `tests/fakes.py`
- Modify: `tests/test_fire.py`

**Interfaces:**
- Produces: `tests/fakes.py` exposing `FakeConnection`, `resp(status, location, body)`, and `LITERAL_BANK` — consumed by Task 3 (and optionally Task 9).
- Consumes: `fastform.fire.main`, `fastform.fire.ExitCode`, real `fastform.classify.classify`, fixtures `f3-viewform.html`, `f4-viewform.html`, `resp-success.bin`, `resp-rejected.bin`, `resp-closed.bin`.

- [ ] **Step 1: Create the shared offline test double**

Create `tests/fakes.py`:

```python
"""Offline test doubles for the network layer.

FakeConnection stands in for transport.WarmConnection: it records the exact
order of calls in .calls and returns canned responses (or raises), so
fire.main() and race._attempt() can be driven through every branch with no
socket, no Chrome store, and no browser subprocess.
"""

from fastform.transport import Response


def resp(status=200, location=None, body=b""):
    """A transport.Response with a fixed elapsed time (never asserted on)."""
    return Response(status=status, location=location, body=body, elapsed_ms=1.0)


class FakeConnection:
    """Records call order in .calls. Each of connect/get/send is either a value
    to return or a BaseException to raise — pass an OSError instance to simulate
    a socket failure at that stage."""

    def __init__(self, *, get=None, send=None, connect=None):
        self.calls = []
        self._get = get
        self._send = send
        self._connect = connect

    def connect(self):
        self.calls.append("connect")
        if isinstance(self._connect, BaseException):
            raise self._connect

    def get(self, path, cookie):
        self.calls.append("get")
        if isinstance(self._get, BaseException):
            raise self._get
        return self._get

    def send(self, blob):
        self.calls.append("send")
        if isinstance(self._send, BaseException):
            raise self._send
        return self._send

    def close(self):
        self.calls.append("close")


#: Matches f3's first question so the pipeline compiles at least one pair.
#: Happy-path fire tests pass --force so f3's other required questions do not
#: block the send.
LITERAL_BANK = [
    {"match": ["What is your full name?"], "value": "Alice Example"},
]
```

- [ ] **Step 2: Write the failing `fire.main()` control-flow tests**

Append to `tests/test_fire.py`. First add imports near the top (after the existing imports):

```python
import contextlib
import io
import sys
import unittest.mock as m
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeConnection, resp, LITERAL_BANK  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
URL = "https://docs.google.com/forms/d/e/TESTID/viewform"


def _f(name):
    return (FIXTURES / name).read_bytes()


class TestFireControlFlow(unittest.TestCase):
    """Drive the real fire.main() through every branch with a FakeConnection.
    Asserts the ordered call log (stronger than a send counter) and exit code.
    No socket, no Chrome store, no browser: WarmConnection, match.load_bank and
    cookies.acquire_cookie_header are patched, and --no-browser is passed."""

    def _run(self, fake, extra_args=()):
        with m.patch("fastform.fire.WarmConnection", return_value=fake), \
             m.patch("fastform.match.load_bank", return_value=LITERAL_BANK), \
             m.patch("fastform.cookies.acquire_cookie_header", return_value="SID=test"), \
             contextlib.redirect_stdout(io.StringIO()):
            code = fire.main(["-u", URL, "--no-browser", *extra_args])
        return code, fake.calls

    # --- happy paths: exactly one send, outcome routed through real classify ---
    def test_recorded_sends_once_and_exits_ok(self):
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(200, body=_f("resp-success.bin")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.OK))
        self.assertEqual(calls, ["connect", "get", "send", "close"])

    def test_rejected_sends_once_and_exits_rejected(self):
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(400, body=_f("resp-rejected.bin")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.REJECTED))
        self.assertEqual(calls, ["connect", "get", "send", "close"])

    def test_closed_response_sends_once_and_exits_closed(self):
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(200, body=_f("resp-closed.bin")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.CLOSED))
        self.assertEqual(calls, ["connect", "get", "send", "close"])

    # --- pre-send early returns: ZERO sends ---
    def test_signed_out_does_not_send(self):
        fake = FakeConnection(get=resp(200, body=b'<div data-sign-in-to-continue="true"></div>'))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.AUTH))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_not_parseable_does_not_send(self):
        fake = FakeConnection(get=resp(200, body=b"<html>closed</html>"))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.NOT_PARSEABLE))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_blockers_do_not_send(self):
        # f4 has a file-upload question -> filled.blockers -> return before send.
        fake = FakeConnection(get=resp(200, body=_f("f4-viewform.html")))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.GAPS))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_gaps_without_force_do_not_send(self):
        # f3 required questions unmatched by LITERAL_BANK, no --force -> GAPS.
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.GAPS))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_missing_token_does_not_send(self):
        # Parseable (zero questions) but no token/tag hidden inputs -> MissingToken.
        body = b"<script>var FB_PUBLIC_LOAD_DATA_ = [null,[null,[]]];</script>"
        fake = FakeConnection(get=resp(200, body=body))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.NOT_PARSEABLE))
        self.assertEqual(calls, ["connect", "get", "close"])

    # --- socket failures: the duplicate-submission guards ---
    def test_connect_failure_is_undetermined_zero_sends(self):
        fake = FakeConnection(connect=OSError("no route"))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.UNDETERMINED))
        self.assertEqual(calls, ["connect", "close"])

    def test_get_failure_is_undetermined_zero_sends(self):
        fake = FakeConnection(get=OSError("reset"))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.UNDETERMINED))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_send_failure_is_undetermined_and_never_resends(self):
        # THE load-bearing test: the send is issued exactly once; a lost reply
        # must NOT trigger a resend. If someone wraps conn.send in a retry loop,
        # this call log grows a second "send" and this test fails.
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=OSError("timeout"))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.UNDETERMINED))
        self.assertEqual(calls, ["connect", "get", "send", "close"])
        self.assertEqual(calls.count("send"), 1)


class TestFirePreambleExits(unittest.TestCase):
    """M2: the cookie-acquisition preamble branches return the right exit code
    and never construct a connection."""

    def _run_raising(self, exc):
        with m.patch("fastform.fire.WarmConnection") as WC, \
             m.patch("fastform.cookies.acquire_cookie_header", side_effect=exc), \
             m.patch("fastform.cookies.resolve_accounts", return_value=[]), \
             contextlib.redirect_stdout(io.StringIO()):
            code = fire.main(["-u", URL, "--no-browser"])
        return code, WC

    def test_no_profile_exits_config_without_connecting(self):
        code, WC = self._run_raising(cookies.NoProfile("no profile"))
        self.assertEqual(code, int(ExitCode.CONFIG))
        WC.assert_not_called()

    def test_live_unsupported_exits_config_without_connecting(self):
        code, WC = self._run_raising(cookies.LiveUnsupported("windows"))
        self.assertEqual(code, int(ExitCode.CONFIG))
        WC.assert_not_called()

    def test_generic_cookie_error_exits_config_without_connecting(self):
        code, WC = self._run_raising(cookies.ChromeCookieError("boom"))
        self.assertEqual(code, int(ExitCode.CONFIG))
        WC.assert_not_called()
```

- [ ] **Step 3: Run — expect PASS**

Run: `python3 -m unittest tests.test_fire -v`
Expected: all new tests PASS alongside the existing `TestDecideExit`/`TestLoadProfile`/`TestFireAuthPreamble`.

- [ ] **Step 4: Run the full suite**

Run: `python3 -m unittest discover -s tests` → all green.

- [ ] **Step 5: Commit**

```bash
git add tests/fakes.py tests/test_fire.py
git commit -m "test: cover fire.main() send path and preamble exits (C1, M2)"
```

---

### Task 3: Test the real `race._attempt()` control flow (C2)

**Files:**
- Modify: `tests/test_race.py`

**Interfaces:**
- Consumes: `fastform.race._attempt`, `fastform.race.Signal`, `tests/fakes.py` (`FakeConnection`, `resp`, `LITERAL_BANK`), fixtures `f3`, `f4`, `resp-success.bin`.

- [ ] **Step 1: Write the failing `_attempt()` tests**

Append to `tests/test_race.py` (add the helper imports near the top first):

```python
import sys
import unittest.mock as m
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeConnection, resp, LITERAL_BANK  # noqa: E402

RFIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
RURL = "https://docs.google.com/forms/d/e/TESTID/viewform"


def _rf(name):
    return (RFIXTURES / name).read_bytes()


class TestAttempt(unittest.TestCase):
    """race._attempt() is the deliberately multi-shot GET-then-maybe-POST cycle.
    Every non-send branch must issue ZERO sends; the two send branches issue
    exactly one. conn is a plain parameter, so no monkeypatch is needed for it —
    only match.load_bank is patched (no config read)."""

    def _attempt(self, fake, *, force=False):
        with m.patch("fastform.match.load_bank", return_value=LITERAL_BANK):
            return race._attempt(fake, "SID=test", RURL, force)

    def test_get_oserror_is_not_open_no_send(self):
        fake = FakeConnection(get=OSError("reset"))
        self.assertEqual(self._attempt(fake), (False, Signal.NOT_OPEN))
        self.assertNotIn("send", fake.calls)

    def test_signed_out_is_auth_no_send(self):
        fake = FakeConnection(get=resp(200, body=b'<div data-sign-in-to-continue="true"></div>'))
        self.assertEqual(self._attempt(fake), (False, Signal.AUTH))
        self.assertNotIn("send", fake.calls)

    def test_not_parseable_is_not_open_no_send(self):
        fake = FakeConnection(get=resp(200, body=b"<html>closed</html>"))
        self.assertEqual(self._attempt(fake), (False, Signal.NOT_OPEN))
        self.assertNotIn("send", fake.calls)

    def test_blockers_are_blocked_no_send(self):
        fake = FakeConnection(get=resp(200, body=_rf("f4-viewform.html")))
        self.assertEqual(self._attempt(fake), (False, Signal.BLOCKED))
        self.assertNotIn("send", fake.calls)

    def test_gaps_without_force_are_blocked_no_send(self):
        fake = FakeConnection(get=resp(200, body=_rf("f3-viewform.html")))
        self.assertEqual(self._attempt(fake, force=False), (False, Signal.BLOCKED))
        self.assertNotIn("send", fake.calls)

    def test_missing_token_is_not_open_no_send(self):
        body = b"<script>var FB_PUBLIC_LOAD_DATA_ = [null,[null,[]]];</script>"
        fake = FakeConnection(get=resp(200, body=body))
        self.assertEqual(self._attempt(fake), (False, Signal.NOT_OPEN))
        self.assertNotIn("send", fake.calls)

    def test_send_oserror_is_unknown_attempted_once(self):
        fake = FakeConnection(get=resp(200, body=_rf("f3-viewform.html")),
                              send=OSError("timeout"))
        self.assertEqual(self._attempt(fake, force=True), (True, Signal.UNKNOWN))
        self.assertEqual(fake.calls.count("send"), 1)

    def test_send_success_is_recorded_once(self):
        fake = FakeConnection(get=resp(200, body=_rf("f3-viewform.html")),
                              send=resp(200, body=_rf("resp-success.bin")))
        self.assertEqual(self._attempt(fake, force=True), (True, Signal.RECORDED))
        self.assertEqual(fake.calls.count("send"), 1)
```

Note: `Signal` is already imported at `tests/test_race.py:9` (`from fastform.race import Action, Signal`). `race` is imported at `:6`.

- [ ] **Step 2: Run — expect PASS**

Run: `python3 -m unittest tests.test_race -v` → all PASS (new `TestAttempt` plus the existing classes).

- [ ] **Step 3: Full suite**

Run: `python3 -m unittest discover -s tests` → all green.

- [ ] **Step 4: Commit**

```bash
git add tests/test_race.py
git commit -m "test: cover race._attempt() every branch, zero-send on non-send paths (C2)"
```

---

### Task 4: Classify closed-marker-with-load-data boundary (M5)

**Files:**
- Modify: `tests/test_classify.py`

**Interfaces:**
- Consumes: `fastform.classify.classify`, `fastform.classify.Outcome`.

- [ ] **Step 1: Write the failing test**

Append a method to `TestClassifyStructural` in `tests/test_classify.py`:

```python
    def test_closedform_text_with_load_data_is_not_closed(self):
        # A re-rendered form page can mention "closedform" (e.g. a footer link)
        # while still carrying FB_PUBLIC_LOAD_DATA_ and a <form action>. The
        # `LOAD_DATA not in body` guard (classify.py:74) must keep this from
        # being misread as CLOSED — it is a live/rejected form.
        body = (
            b"<script>var FB_PUBLIC_LOAD_DATA_ = [];</script>"
            b'<a href="/forms/d/e/X/closedform">closedform</a>'
            b'<form action="https://docs.google.com/forms/d/e/X/formResponse">'
        )
        self.assertEqual(classify(200, None, body), Outcome.REJECTED)
```

- [ ] **Step 2: Run — expect PASS**

Run: `python3 -m unittest tests.test_classify -v` → PASS (the existing closed-page test using `resp-closed.bin` still passes).

- [ ] **Step 3: Commit**

```bash
git add tests/test_classify.py
git commit -m "test: closedform text with load-data is not CLOSED (M5)"
```

---

### Task 5: Cookie header assembly + profile selection (H2 + keychain)

**Files:**
- Modify: `tests/test_cookies.py`

**Interfaces:**
- Consumes: `cookies.cookie_header_from_chrome`, `cookies._decrypt_profile`, `cookies.LiveConfig`, `cookies.ChromeProfile`, `cookies.derive_key`, `cookies.keychain_secret`, `cookies.ChromeCookieError`. Reuses the existing `subprocess`/`sqlite3`/`tempfile` imports already at the top of `tests/test_cookies.py`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cookies.py` (the module already imports `sqlite3`, `subprocess`, `tempfile`, `unittest`, `Path`, and `from unittest.mock import MagicMock, patch`; add `import unittest.mock as m` at the top if not present):

```python
class TestCookieHeaderFromChrome(unittest.TestCase):
    """Wrong-account canary: the assembled header must come from the requested
    profile and no other. Real openssl round-trip (same dependency the existing
    decrypt tests use), temp sqlite Cookies DBs, no real Chrome, no network."""

    SECRET = "known-secret"
    ITERS = 1  # single iteration for speed; must match what the test encrypts with

    def _key(self):
        return cookies.derive_key(self.SECRET, self.ITERS)

    def _encrypt(self, plaintext: bytes) -> bytes:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc", "-K", self._key().hex(),
             "-iv", (b" " * 16).hex()],
            input=plaintext, capture_output=True, check=True,
        )
        return b"v10" + proc.stdout

    def _write_profile(self, root, name, rows):
        # rows: list of (cookie_name_str, plaintext_value_bytes)
        prof = root / name
        prof.mkdir()
        con = sqlite3.connect(prof / "Cookies")
        con.execute(
            "CREATE TABLE cookies (host_key TEXT, name TEXT, encrypted_value BLOB)"
        )
        con.executemany(
            "INSERT INTO cookies VALUES (?,?,?)",
            [(".google.com", n, self._encrypt(v)) for n, v in rows],
        )
        con.commit()
        con.close()

    def test_header_comes_from_the_named_profile_not_another(self):
        root = Path(tempfile.mkdtemp())
        # Profile A has MORE cookies, so it sorts first — but we ask for B.
        self._write_profile(root, "Profile A",
                            [("SID", b"alice-value"), ("HSID", b"a1"), ("SSID", b"a2")])
        self._write_profile(root, "Profile B",
                            [("SID", b"bob-value"), ("HSID", b"b1")])
        cfg = cookies.LiveConfig(chrome_root=root, iterations=self.ITERS,
                                 secret_fn=lambda: self.SECRET)
        header = cookies.cookie_header_from_chrome("Profile B", cfg)
        self.assertIn("SID=bob-value", header)
        self.assertNotIn("alice-value", header)


class TestDecryptProfileJar(unittest.TestCase):
    """Jar-assembly logic in isolation: decrypt_value is stubbed, so no openssl.
    Proves first-wins dedup and the empty-jar guard deterministically."""

    def test_first_value_wins_on_duplicate_name(self):
        prof = cookies.ChromeProfile("Profile 1", Path("/unused"), 3)
        rows = [("SID", b"blob1"), ("SID", b"blob2"), ("HSID", b"blobh")]
        mapping = {b"blob1": "first", b"blob2": "second", b"blobh": "h"}
        cfg = cookies.LiveConfig(Path("/x"), 1, lambda: "s")
        with m.patch("fastform.cookies._read_cookies", return_value=rows), \
             m.patch("fastform.cookies.decrypt_value",
                     side_effect=lambda blob, key: mapping[blob]):
            header = cookies._decrypt_profile(prof, cfg)
        self.assertIn("SID=first", header)
        self.assertNotIn("second", header)
        self.assertIn("HSID=h", header)

    def test_empty_jar_raises(self):
        prof = cookies.ChromeProfile("Profile 1", Path("/unused"), 1)
        cfg = cookies.LiveConfig(Path("/x"), 1, lambda: "s")
        with m.patch("fastform.cookies._read_cookies", return_value=[("SID", b"junk")]), \
             m.patch("fastform.cookies.decrypt_value", return_value=None):
            with self.assertRaises(cookies.ChromeCookieError):
                cookies._decrypt_profile(prof, cfg)


class TestKeychainSecret(unittest.TestCase):
    """Not part of H2's wrong-account risk (it fails loud/closed before any
    decryption), but the audit asks for its failure path. Patch subprocess.run
    — no real Keychain access."""

    def test_nonzero_return_raises(self):
        class P:
            returncode = 1
            stdout = ""
            stderr = "user denied"
        with m.patch("fastform.cookies.subprocess.run", return_value=P()):
            with self.assertRaises(cookies.ChromeCookieError):
                cookies.keychain_secret()

    def test_success_returns_trimmed_secret(self):
        class P:
            returncode = 0
            stdout = "the-secret\n"
            stderr = ""
        with m.patch("fastform.cookies.subprocess.run", return_value=P()):
            self.assertEqual(cookies.keychain_secret(), "the-secret")
```

- [ ] **Step 2: Run — expect PASS**

Run: `python3 -m unittest tests.test_cookies -v` → all PASS (requires `openssl` on PATH, as the existing `TestDecryptValue` already does).

- [ ] **Step 3: Verify the canary actually bites (sanity, then revert)**

Temporarily change `cookie_header_from_chrome`'s chosen profile to `profiles[0]` in memory only by editing the test to request `"Profile A"` and confirm the canary assertion fails; then restore the test to `"Profile B"`. (Do not edit production; this is a one-off local sanity check — skip if confident.)

- [ ] **Step 4: Full suite + commit**

Run: `python3 -m unittest discover -s tests` → all green.

```bash
git add tests/test_cookies.py
git commit -m "test: cookie header assembly, wrong-account canary, keychain failure (H2)"
```

---

### Task 6: Cross-platform browser fallback (H1)

**Files:**
- Modify: `fastform/fire.py:65-72`
- Modify: `tests/test_fire.py`

**Interfaces:**
- Produces: `fire.open_in_browser(url, platform=sys.platform)` — signature gains an optional `platform` argument (default preserves existing callers). Internal helper `fire._browser_argv(url, platform)`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_fire.py`:

```python
class TestOpenInBrowser(unittest.TestCase):
    def test_macos_uses_open(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="darwin")
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0], ["open", "https://x"])

    def test_linux_uses_xdg_open(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="linux")
        self.assertEqual(popen.call_args.args[0], ["xdg-open", "https://x"])

    def test_windows_uses_start(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="win32")
        self.assertEqual(popen.call_args.args[0][:3], ["cmd", "/c", "start"])

    def test_unknown_platform_opens_nothing(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="sunos5")
        popen.assert_not_called()

    def test_missing_launcher_is_swallowed(self):
        with m.patch("fastform.fire.subprocess.Popen", side_effect=FileNotFoundError()):
            fire.open_in_browser("https://x", platform="linux")  # must not raise
```

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_fire.TestOpenInBrowser -v`
Expected: FAIL — `open_in_browser()` takes no `platform` argument, and Linux/Windows/unknown behavior is wrong.

- [ ] **Step 3: Implement the platform gate**

Replace `open_in_browser` in `fastform/fire.py:65-72` with:

```python
def _browser_argv(url: str, platform: str) -> list[str] | None:
    """The launcher argv for opening `url` on this OS, or None if none is known."""
    if platform == "darwin":
        return ["open", url]
    if platform.startswith("linux"):
        return ["xdg-open", url]
    if platform == "win32":
        return ["cmd", "/c", "start", "", url]
    return None


def open_in_browser(url: str, platform: str = sys.platform) -> None:
    """Start the browser fallback loading in parallel. Costs nothing if unused,
    and never raises — an unknown OS or a missing launcher just means no tab
    opens (macOS behaviour is unchanged: `open`)."""
    argv = _browser_argv(url, platform)
    if argv is None:
        return
    try:
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
```

The call site (`fire.py:126-127`, `open_in_browser(args.url)`) is unchanged — it uses the default `platform`.

- [ ] **Step 4: Run — expect PASS, and confirm macOS is unchanged**

Run: `python3 -m unittest tests.test_fire -v` → all PASS, including the C1 tests (they pass `--no-browser`, so unaffected).
Confirm the macOS argv assertion (`["open", "https://x"]`) passes — behavior preserved on the dev platform.

- [ ] **Step 5: Full suite + commit**

Run: `python3 -m unittest discover -s tests` → all green.

```bash
git add fastform/fire.py tests/test_fire.py
git commit -m "fix: open the browser fallback on Linux/Windows too (H1)"
```

---

### Task 7: Documentation truth pass (H3, M3, M4)

**Files:**
- Modify: `CLAUDE.md` (H3 ×5, M4)
- Modify: `README.md` (M3)
- Modify: `fastform/cookies.py:7` (M4 docstring only — no executable change)

**Interfaces:** none (docs + one docstring).

- [ ] **Step 1: Correct the five false `CLAUDE.md` claims (H3)**

In `CLAUDE.md`, make these content-matched edits:

1. Delete the stale note: `Note: the README references \`tools/dryrun.py\`; that file was never built. \`fire\` is the only runnable entrypoint.` — `dryrun.py` exists with tests. Replace with a line noting the runnable entrypoints: `fire` (primary), plus `race`, and the `tools/` scripts (`dryrun`, `calibrate`, `probe`, `scaffold`, `auth-check`).
2. In the commands block, change `# Run the tool (the only entrypoint).` to `# Run the tool (primary entrypoint; see README Status for the others).`
3. Change `macOS only, Python 3.11+ ...` in "What this is" to `macOS/Linux for live cookie reads; stored (paste-once) auth on any OS incl. Windows. Python 3.11+ ...`.
4. Change `Only Phases 0–4 are built ... Phases 5–8 ... are unbuilt` to reflect reality: the pipeline + `fire`, plus `race` (scheduled multi-attempt), `calibrate`, `probe`, and `scaffold` are built and tested; the clipboard/hold daemon (`intake.py`/`tui.py`/`daemon.py`) and cookie auto-refresh remain unbuilt. Point at `README.md` Status.
5. In the architecture section and pipeline diagram, correct "wired together only in `fire.py`" / "the ONLY place touching network + domain together" / "`fire` is the only module that decides whether to send": note that `race.py` is a second orchestrator that also decides to send (bounded by its own guards), and add `race.py` and `resolve.py` to the pipeline listing.

- [ ] **Step 2: Fix the README entrypoint count (M3)**

In `README.md`, change `resolved automatically across all four entrypoints` to `resolved automatically across every entrypoint` (there are six callers of `resolve.resolve_and_report`: `fire`, `race`, `dryrun`, `probe`, `calibrate`, `scaffold`).

- [ ] **Step 3: Correct the `load()` description (M4)**

In `fastform/cookies.py:7`, reword the docstring line `\`load()\` remains only as a manual override for a hand-pasted header.` to state that `load()`/`stored_header()` is the supported **stored** auth backend (the Windows default and documented portable path), read via `acquire_cookie_header`, not merely a manual fallback. Change **only** the docstring text — no executable line changes.
In `CLAUDE.md`, apply the same correction to the sentence describing `cookies.load()` as existing "only as a manual override".

- [ ] **Step 4: Verify no false claim remains**

Run: `grep -n "never built\|the only entrypoint\|only runnable entrypoint\|macOS only\|all four entrypoints" CLAUDE.md README.md`
Expected: no matches (every corrected phrase is gone).
Run: `git diff --stat fastform/cookies.py` — confirm the only change is within the docstring block (lines 1-8), no code.

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md README.md fastform/cookies.py
git commit -m "docs: correct entrypoint/platform/phase/orchestrator claims (H3, M3, M4)"
```

---

### Task 8: Wire the field-type constants into scaffold (L2)

**Files:**
- Modify: `tools/scaffold.py:20,23-27`

**Interfaces:**
- Consumes: the 11 `TYPE_*` constants from `fastform.parse`.
- Produces: no behavior change — `type_label()` output is identical.

- [ ] **Step 1: Confirm the current behavior is covered**

Run: `python3 -m unittest tests.test_scaffold -v` → all PASS (this is the green baseline the change must preserve).

- [ ] **Step 2: Import the named constants**

In `tools/scaffold.py:20`, replace:

```python
from fastform.parse import BLOCKER_TYPES, CHOICE_TYPES, TYPE_SECTION  # noqa: E402
```

with:

```python
from fastform.parse import (  # noqa: E402
    BLOCKER_TYPES, CHOICE_TYPES,
    TYPE_SHORT_ANSWER, TYPE_PARAGRAPH, TYPE_MULTIPLE_CHOICE, TYPE_DROPDOWN,
    TYPE_CHECKBOXES, TYPE_LINEAR_SCALE, TYPE_GRID, TYPE_SECTION,
    TYPE_DATE, TYPE_TIME, TYPE_FILE_UPLOAD,
)
```

- [ ] **Step 3: Re-key `TYPE_LABELS` on the named constants**

Replace `tools/scaffold.py:23-27`:

```python
TYPE_LABELS = {
    0: "short text", 1: "paragraph", 2: "multiple choice", 3: "dropdown",
    4: "checkboxes", 5: "linear scale", 7: "grid", 8: "section",
    9: "date", 10: "time", 13: "file upload",
}
```

with:

```python
TYPE_LABELS = {
    TYPE_SHORT_ANSWER: "short text", TYPE_PARAGRAPH: "paragraph",
    TYPE_MULTIPLE_CHOICE: "multiple choice", TYPE_DROPDOWN: "dropdown",
    TYPE_CHECKBOXES: "checkboxes", TYPE_LINEAR_SCALE: "linear scale",
    TYPE_GRID: "grid", TYPE_SECTION: "section",
    TYPE_DATE: "date", TYPE_TIME: "time", TYPE_FILE_UPLOAD: "file upload",
}
```

(The integer keys are identical — `0,1,2,3,4,5,7,8,9,10,13` — so `type_label()` is unchanged.)

- [ ] **Step 4: Verify behavior-neutral**

Run: `python3 -m unittest tests.test_scaffold -v` → all PASS, unchanged.
Run: `grep -nE "^\s*[0-9]+: \"" tools/scaffold.py` → no raw-int-keyed label entries remain.
Run: `grep -n "TYPE_PARAGRAPH\|TYPE_LINEAR_SCALE\|TYPE_DATE\|TYPE_TIME" tools/scaffold.py` → the four formerly-unused constants are now referenced.

- [ ] **Step 5: Commit**

```bash
git add tools/scaffold.py
git commit -m "refactor: key scaffold TYPE_LABELS on parse's named constants (L2)"
```

---

### Task 9 (OPTIONAL): Test `calibrate._one_sample` (L4)

Skippable — `calibrate` is an opt-in, `--yes`-gated measurement tool; a bug here affects measurement accuracy, not submission safety. Do it only if cheap.

**Files:**
- Modify: `tests/test_calibrate.py`

**Interfaces:**
- Consumes: `calibrate._one_sample`, `fastform.classify.Outcome`, `tests/fakes.py`, fixtures `f3`, `resp-success.bin`.

- [ ] **Step 1: Write the tests**

Append to `tests/test_calibrate.py` (it already puts `tools/` on `sys.path` and imports `calibrate`; add the `fakes` import and fixtures path):

```python
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from fakes import FakeConnection, resp, LITERAL_BANK  # noqa: E402
import unittest.mock as _m  # noqa: E402
from fastform.classify import Outcome  # noqa: E402

_CFIX = _Path(__file__).resolve().parent.parent / "fixtures"
_CURL = "https://docs.google.com/forms/d/e/TESTID/viewform"


class TestOneSample(unittest.TestCase):
    def test_returns_latency_and_outcome(self):
        fake = FakeConnection(get=resp(200, body=(_CFIX / "f3-viewform.html").read_bytes()),
                              send=resp(200, body=(_CFIX / "resp-success.bin").read_bytes()))
        with _m.patch("fastform.match.load_bank", return_value=LITERAL_BANK):
            result = calibrate._one_sample(fake, "SID=x", _CURL)
        self.assertIsNotNone(result)
        _ms, outcome = result
        self.assertEqual(outcome, Outcome.RECORDED)

    def test_socket_error_returns_none(self):
        fake = FakeConnection(get=OSError("boom"))
        self.assertIsNone(calibrate._one_sample(fake, "SID=x", _CURL))
```

- [ ] **Step 2: Run + commit**

Run: `python3 -m unittest tests.test_calibrate -v` → PASS. Full suite green.

```bash
git add tests/test_calibrate.py
git commit -m "test: cover calibrate._one_sample happy and failure paths (L4)"
```

---

## Final validation (after all tasks)

- [ ] **Green fresh checkout.** With no `config/answers.toml` present, `python3 -m unittest discover -s tests` → 0 failures, 0 errors. (Move the file aside or use a clean clone to confirm.)
- [ ] **Behavior preserved.** `git diff --name-only <branch-base>..HEAD` shows production changes only in `fastform/fire.py` (H1), `tools/scaffold.py` (L2), and `fastform/cookies.py` (M4 — `git diff fastform/cookies.py` must show only docstring lines). Everything else is under `tests/`, `CLAUDE.md`, `README.md`, `docs/`.
- [ ] **Duplicate-submission invariant is executable.** `tests/test_fire.py::TestFireControlFlow::test_send_failure_is_undetermined_and_never_resends` fails if a resend is introduced.
- [ ] **Wrong-account invariant is executable.** `tests/test_cookies.py::TestCookieHeaderFromChrome::test_header_comes_from_the_named_profile_not_another` fails if selection reads the wrong profile.
- [ ] **No-network / no-secret check on new tests.** `grep -rn "docs.google.com\|accounts.google\|CHROME_ROOT\|Library/Application Support" tests/` returns only `127.0.0.1`-free synthetic URLs used as parse inputs (never as a live connection target) — no test constructs a real connection.
- [ ] **Docs match code.** The Task 7 grep returns no false claims.

**Expected final state:** 218 existing tests (all green) + ~25 new (Task 2 ~14, Task 3 ~8, Task 4 ~1, Task 5 ~5, Task 6 ~5, Task 9 optional ~2). Zero failures/errors on a fresh checkout. Production code changed in exactly three files; runtime behavior changed only for the cross-platform browser fallback.
```
