# Auth Cookie Providers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (or subagent-driven-development) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Google-auth cookies available on macOS + Linux (live-read) and on any OS including Windows (a pasted header, refreshed), behind one entry point, without changing the pipeline.

**Architecture:** `cookies.py` gains a backend seam. A live backend decrypts Chrome's store (macOS today + Linux new); a stored backend reads a pasted `config/cookies.txt` and refreshes the rotating token. `acquire_cookie_header(profile)` dispatches by `[auth] method` + platform and raises typed errors the callers map to existing exit codes.

**Tech Stack:** Python stdlib only (`hashlib`, `sqlite3`, `subprocess`→`openssl`, `tomllib`, `http.client`), `unittest`.

**Design:** `docs/superpowers/specs/2026-08-08-auth-providers-design.md`

## Global Constraints

- `fastform/` is **stdlib only** — no third-party packages.
- Tests use `unittest`, never pytest. **No network, no real Chrome, no real Keychain/Secret Service** in any test — inject the secret source and the network connection.
- **macOS behaviour is preserved**: every existing test in `tests/test_cookies.py` still passes unchanged after each task.
- `fire` stays single-shot; `race` bounded; classify by structure — none of that is touched.
- **Credentials never enter git.** The hygiene task fails unless `git ls-files config/` shows no real credential file tracked.
- Cookie values are decrypted in memory and never logged.

---

### Task 1: Platform-parameterise the live backend (macOS preserved)

Refactor the fixed macOS constants into a per-platform config, threading the PBKDF2 iteration count through `derive_key`. No behaviour change on macOS.

**Files:**
- Modify: `fastform/cookies.py`
- Test: `tests/test_cookies.py`

**Interfaces:**
- Produces: `derive_key(secret: str, iterations: int) -> bytes`; `LiveConfig` dataclass `(chrome_root: Path, iterations: int, secret_fn: Callable[[], str])`; `_live_config(platform: str) -> LiveConfig` (raises `LiveUnsupported` on `"win32"`).

- [ ] **Step 1: Write the failing test**

```python
class TestLiveConfig(unittest.TestCase):
    def test_macos_config(self):
        cfg = cookies._live_config("darwin")
        self.assertEqual(cfg.iterations, 1003)
        self.assertIn("Google/Chrome", str(cfg.chrome_root))

    def test_linux_config(self):
        cfg = cookies._live_config("linux")
        self.assertEqual(cfg.iterations, 1)
        self.assertIn(".config/google-chrome", str(cfg.chrome_root))

    def test_windows_live_unsupported(self):
        with self.assertRaises(cookies.LiveUnsupported):
            cookies._live_config("win32")

    def test_derive_key_takes_iterations(self):
        k1003 = cookies.derive_key("secret", 1003)
        k1 = cookies.derive_key("secret", 1)
        self.assertEqual(len(k1003), 16)
        self.assertNotEqual(k1003, k1)
```

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_cookies.TestLiveConfig -v`
Expected: FAIL (`LiveConfig`/`_live_config`/`LiveUnsupported` undefined; `derive_key` takes one arg).

- [ ] **Step 3: Implement**

Add near the top-level exception, and replace the macOS-only constants:

```python
import sys
from collections.abc import Callable

class LiveUnsupported(ChromeCookieError):
    """Live-read is not available on this OS (Windows)."""

@dataclass
class LiveConfig:
    chrome_root: Path
    iterations: int
    secret_fn: "Callable[[], str]"

def _macos_secret() -> str:
    return keychain_secret()

def _live_config(platform: str) -> LiveConfig:
    if platform == "darwin":
        return LiveConfig(
            Path.home() / "Library/Application Support/Google/Chrome",
            1003, _macos_secret,
        )
    if platform.startswith("linux"):
        return LiveConfig(
            Path.home() / ".config/google-chrome", 1, _linux_secret,
        )
    raise LiveUnsupported(
        'live-read is unsupported on this OS — set [auth] method = "stored" '
        "in config/profile.toml"
    )
```

Change `derive_key` to take iterations:

```python
def derive_key(secret: str, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha1", secret.encode(), _SALT, iterations, _KEY_LENGTH)
```

`_linux_secret` is defined in Task 2 — add a temporary stub so imports resolve:

```python
def _linux_secret() -> str:  # real body in Task 2
    raise ChromeCookieError("Linux secret source not yet implemented")
```

Update `_decrypt_profile` and `cookie_header_from_chrome`/`list_profiles`/`resolve_accounts` to take the config's `chrome_root` and `iterations` instead of the module constants `CHROME_ROOT`/`_ITERATIONS`. Keep `CHROME_ROOT` as a module alias for macOS so existing tests that reference it still resolve:

```python
def _decrypt_profile(chosen: ChromeProfile, cfg: LiveConfig) -> str:
    key = derive_key(cfg.secret_fn(), cfg.iterations)
    ...

def cookie_header_from_chrome(profile: str, cfg: LiveConfig | None = None) -> str:
    cfg = cfg or _live_config(sys.platform)
    profiles = list_profiles(cfg.chrome_root)
    ...
    return _decrypt_profile(chosen, cfg)
```

Give `list_profiles(root=None)` a default of `_live_config(sys.platform).chrome_root` **only on a supported OS**; on an unsupported OS the default lookup would raise, so keep the existing `root or CHROME_ROOT` default and set `CHROME_ROOT = Path.home() / "Library/Application Support/Google/Chrome"` unchanged. (macOS default preserved; Linux/stored callers always pass a root or go through `_live_config`.)

- [ ] **Step 4: Run new + existing cookie tests — expect PASS**

Run: `python3 -m unittest tests.test_cookies -v`
Expected: all PASS (new `TestLiveConfig` + every pre-existing test unchanged).

- [ ] **Step 5: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "refactor(cookies): parameterise live backend by platform"
```

---

### Task 2: Linux live secret source

Implement `_linux_secret`: Secret Service via `secret-tool`, falling back to the `"peanuts"` password used for `v10` cookies when no keyring is present.

**Files:**
- Modify: `fastform/cookies.py`
- Test: `tests/test_cookies.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `_linux_secret(*, run=subprocess.run) -> str` (injectable subprocess for testing).

- [ ] **Step 1: Write the failing test**

```python
class TestLinuxSecret(unittest.TestCase):
    def test_uses_secret_tool_output(self):
        class P: returncode = 0; stdout = "keyring-pass\n"; stderr = ""
        got = cookies._linux_secret(run=lambda *a, **k: P())
        self.assertEqual(got, "keyring-pass")

    def test_falls_back_to_peanuts(self):
        class P: returncode = 1; stdout = ""; stderr = "no such item"
        got = cookies._linux_secret(run=lambda *a, **k: P())
        self.assertEqual(got, "peanuts")
```

- [ ] **Step 2: Run — expect FAIL** (stub raises)

Run: `python3 -m unittest tests.test_cookies.TestLinuxSecret -v`

- [ ] **Step 3: Implement** (replace the Task 1 stub)

```python
def _linux_secret(*, run=subprocess.run) -> str:
    """Chrome's Linux encryption password: from the Secret Service if present,
    else the hardcoded "peanuts" used for v10 cookies with no keyring."""
    proc = run(
        ["secret-tool", "lookup", "application", "chrome"],
        capture_output=True, text=True, timeout=30,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return "peanuts"
```

- [ ] **Step 4: Run — expect PASS**

Run: `python3 -m unittest tests.test_cookies.TestLinuxSecret -v`

- [ ] **Step 5: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "feat(cookies): Linux secret source (secret-tool + peanuts fallback)"
```

**Manual verification (out of the test suite, once):** on a real Linux Chrome,
`cookie_header_from_chrome("Default", cookies._live_config("linux"))` returns a
header that `verify()` accepts. Record the result in the PR description. If the
constants are wrong, fix here before merge.

---

### Task 3: Stored backend — paste-only core

`stored_header()` returns the pasted header; `verify_stored()` checks it. No refresh yet (Task 7 adds it transparently).

**Files:**
- Modify: `fastform/cookies.py`
- Test: `tests/test_cookies.py`

**Interfaces:**
- Consumes: existing `load(path)`, `verify(header)`.
- Produces: `StoredCredentialMissing(ChromeCookieError)`; `stored_header(path=None) -> str`; `verify_stored(path=None) -> tuple[bool, str | None]`.

- [ ] **Step 1: Write the failing test**

```python
class TestStoredBackend(unittest.TestCase):
    def test_missing_file_raises(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"
            with self.assertRaises(cookies.StoredCredentialMissing):
                cookies.stored_header(p)

    def test_empty_file_raises(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"; p.write_text("  ", encoding="utf-8")
            with self.assertRaises(cookies.StoredCredentialMissing):
                cookies.stored_header(p)

    def test_returns_pasted_header(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"
            p.write_text("SID=abc; __Secure-1PSIDTS=old", encoding="utf-8")
            self.assertEqual(cookies.stored_header(p), "SID=abc; __Secure-1PSIDTS=old")
```

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_cookies.TestStoredBackend -v`

- [ ] **Step 3: Implement**

```python
class StoredCredentialMissing(ChromeCookieError):
    """No pasted credential in config/cookies.txt."""

def stored_header(path: Path | None = None) -> str:
    path = path or DEFAULT_PATH
    try:
        return load(path)   # strips a "Cookie:" prefix, raises ValueError if empty
    except FileNotFoundError:
        raise StoredCredentialMissing(
            f"no stored credential at {path} — paste a Cookie header "
            "(DevTools -> Network -> a docs.google.com request -> Cookie:)"
        )
    except ValueError:
        raise StoredCredentialMissing(f"{path} is empty — paste a Cookie header")

def verify_stored(path: Path | None = None) -> tuple[bool, str | None]:
    return verify(stored_header(path))
```

(`DEFAULT_PATH` is the existing `config/cookies.txt`.)

- [ ] **Step 4: Run — expect PASS**

Run: `python3 -m unittest tests.test_cookies.TestStoredBackend -v`

- [ ] **Step 5: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "feat(cookies): stored backend (paste-only) with verify_stored"
```

---

### Task 4: `load_auth_method` + `acquire_cookie_header` dispatcher

The single entry point callers use. Pure dispatch by method + platform, raising typed errors.

**Files:**
- Modify: `fastform/cookies.py`
- Test: `tests/test_cookies.py`

**Interfaces:**
- Consumes: `_live_config`, `cookie_header_from_chrome`, `stored_header`.
- Produces: `NoProfile(ChromeCookieError)`; `AuthExpired(Exception)`; `PROFILE_CONFIG: Path`; `load_auth_method(path=None) -> str` (`"live"`|`"stored"`|`""` when unset); `acquire_cookie_header(profile: str | None, *, method: str | None = None, platform: str = sys.platform) -> str`. Unset method resolves to a **platform default**: `stored` on `win32`, `live` elsewhere.

- [ ] **Step 1: Write the failing test**

```python
class TestAcquireDispatch(unittest.TestCase):
    def test_live_no_profile_raises_noprofile(self):
        with self.assertRaises(cookies.NoProfile):
            cookies.acquire_cookie_header(None, method="live", platform="darwin")

    def test_explicit_live_on_windows_raises_unsupported(self):
        with self.assertRaises(cookies.LiveUnsupported):
            cookies.acquire_cookie_header("Default", method="live", platform="win32")

    def test_windows_unset_defaults_to_stored(self):
        # No method set + Windows -> stored automatically (no profile.toml edit).
        import tempfile, unittest.mock as m
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"; p.write_text("SID=x", encoding="utf-8")
            with m.patch.object(cookies, "DEFAULT_PATH", p), \
                 m.patch.object(cookies, "load_auth_method", return_value=""):
                got = cookies.acquire_cookie_header(None, platform="win32")
        self.assertEqual(got, "SID=x")

    def test_macos_unset_defaults_to_live(self):
        # No method set + macOS + no profile -> live path -> NoProfile.
        import unittest.mock as m
        with m.patch.object(cookies, "load_auth_method", return_value=""):
            with self.assertRaises(cookies.NoProfile):
                cookies.acquire_cookie_header(None, platform="darwin")

    def test_stored_ignores_profile(self):
        import tempfile, unittest.mock as m
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"; p.write_text("SID=x", encoding="utf-8")
            with m.patch.object(cookies, "DEFAULT_PATH", p):
                got = cookies.acquire_cookie_header(
                    None, method="stored", platform="darwin")
        self.assertEqual(got, "SID=x")

    def test_load_auth_method_default_empty(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cookies.load_auth_method(Path(d) / "nope.toml"), "")

    def test_load_auth_method_reads_stored(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "profile.toml"
            p.write_text('[auth]\nmethod = "stored"\n', encoding="utf-8")
            self.assertEqual(cookies.load_auth_method(p), "stored")
```

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_cookies.TestAcquireDispatch -v`

- [ ] **Step 3: Implement**

```python
import tomllib

PROFILE_CONFIG = Path(__file__).resolve().parent.parent / "config" / "profile.toml"

class NoProfile(ChromeCookieError):
    """Live method, but no Chrome profile was chosen."""

class AuthExpired(Exception):
    """A stored credential no longer authenticates."""

def load_auth_method(path: Path | None = None) -> str:
    """Explicit [auth] method, or "" when unset (caller applies a platform default)."""
    path = path or PROFILE_CONFIG
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, tomllib.TOMLDecodeError):
        return ""
    method = data.get("auth", {}).get("method", "")
    return method if method in ("live", "stored") else ""

def acquire_cookie_header(profile, *, method=None, platform=sys.platform) -> str:
    method = method or load_auth_method()
    if not method:                        # unset -> platform default
        method = "stored" if platform == "win32" else "live"
    if method == "stored":
        return stored_header()            # refresh added in Task 7
    cfg = _live_config(platform)          # raises LiveUnsupported on Windows (explicit live)
    if not profile:
        raise NoProfile("no Chrome profile chosen for live-read")
    return cookie_header_from_chrome(profile, cfg)
```

- [ ] **Step 4: Run — expect PASS**

Run: `python3 -m unittest tests.test_cookies.TestAcquireDispatch -v`

- [ ] **Step 5: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "feat(cookies): acquire_cookie_header dispatcher + [auth] method"
```

---

### Task 5: Swap the caller auth preamble (5 entrypoints)

Replace each caller's `profile = args.profile or load_profile(); if not profile: list; exit 7` + `cookie_header_from_chrome(...)` with a single `acquire_cookie_header` call and typed-error handling. The pipeline below it is untouched.

**Files:**
- Modify: `fastform/fire.py`, `fastform/race.py`, `tools/scaffold.py`, `tools/dryrun.py`, `tools/calibrate.py`
- Test: `tests/test_fire.py` (or the nearest existing CLI test module per caller)

**Interfaces:**
- Consumes: `cookies.acquire_cookie_header`, `cookies.NoProfile`, `cookies.StoredCredentialMissing`, `cookies.LiveUnsupported`, `cookies.ChromeCookieError`, `cookies.AuthExpired`, `cookies.resolve_accounts`.

- [ ] **Step 1: Write the failing test** (fire; mirror for others as smoke)

```python
class TestFireAuthPreamble(unittest.TestCase):
    def test_stored_missing_exits_config(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.acquire_cookie_header",
                     side_effect=cookies.StoredCredentialMissing("paste a header")), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", "https://docs.google.com/forms/d/e/ID/viewform"])
        self.assertEqual(code, int(fire.ExitCode.CONFIG))
        self.assertIn("paste", buf.getvalue())

    def test_auth_expired_exits_auth(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.acquire_cookie_header",
                     side_effect=cookies.AuthExpired("re-capture")), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", "https://docs.google.com/forms/d/e/ID/viewform"])
        self.assertEqual(code, int(fire.ExitCode.AUTH))
```

(Patch `fastform.cookies.acquire_cookie_header` via the module attribute so the
mock is seen; call the entrypoints through `fire.main` etc.)

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_fire.TestFireAuthPreamble -v`

- [ ] **Step 3: Implement — the canonical preamble**

In each caller's `main`, replace the profile-gate + cookie-load block with this
exact shape (adjust only the local `ExitCode` reference the module already uses):

```python
    try:
        cookie = cookies.acquire_cookie_header(args.profile)
    except cookies.NoProfile:
        print("NO PROFILE SET. Set [chrome] profile in config/profile.toml "
              "(or pass --profile), or set [auth] method = \"stored\".")
        try:
            for prof, email in cookies.resolve_accounts():
                print(f"  {prof.name:12} {email or '(not authenticated)'}")
        except cookies.ChromeCookieError as exc:
            print(f"  (could not list profiles: {exc})")
        return int(ExitCode.CONFIG)
    except cookies.StoredCredentialMissing as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    except cookies.LiveUnsupported as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    except cookies.AuthExpired as exc:
        print(f"AUTH: {exc}")
        return int(ExitCode.AUTH)
    except cookies.ChromeCookieError as exc:
        print(f"COOKIE ERROR: {exc}")
        return int(ExitCode.CONFIG)
```

Delete the now-dead `profile = args.profile or load_profile()` gate and the old
`cookie_header_from_chrome` call in each caller. Keep `load_profile` imported
only where still used (`race`/`calibrate` print the profile name — have them
call `cookies.load_auth_method()` for the banner instead, or drop the profile
from the banner). Remove orphaned imports your change creates.

- [ ] **Step 4: Run — expect PASS + full suite**

Run: `python3 -m unittest discover -s tests`
Expected: all PASS; the live path's exit codes are unchanged (the mock exercises the new branches).

- [ ] **Step 5: Commit**

```bash
git add fastform/fire.py fastform/race.py tools/scaffold.py tools/dryrun.py tools/calibrate.py tests/
git commit -m "feat: route all entrypoints through acquire_cookie_header"
```

---

### Task 6: RotateCookies spike (MANUAL — gates Task 7 only)

Not a TDD task and **not shipped**. A throwaway script the human runs once with real credentials to decide whether refresh is viable. Everything above ships regardless of the outcome.

**Files:**
- Create (throwaway, git-ignored): `tools/spike_rotate.py`

- [ ] **Step 1: Write the spike script**

```python
"""THROWAWAY spike: does accounts.google.com/RotateCookies return a fresh
rotating token for our stored cookies? Run once, read output, then delete.
Reads config/cookies.txt. Makes ONE POST. Appends no form rows."""
import http.client, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastform import cookies

header = cookies.stored_header()
conn = http.client.HTTPSConnection("accounts.google.com", timeout=15)
conn.request("POST", "/RotateCookies",
             body=b"", headers={"Cookie": header, "User-Agent": cookies.USER_AGENT})
resp = conn.getresponse()
body = resp.read()
print("status:", resp.status)
for k, v in resp.getheaders():
    if k.lower() == "set-cookie":
        print("set-cookie:", v[:120])
print("body[:200]:", body[:200])
```

- [ ] **Step 2: Human runs it** (add `tools/spike_rotate.py` to `.gitignore` first so it is never committed)

Run: `python3 tools/spike_rotate.py`
Record in the PR: the status, which `__Secure-*PSIDTS` cookies appear in
`Set-Cookie`, and whether re-`verify()`ing the spliced header still authenticates.

- [ ] **Step 3: Decide**
  - **Go** → Task 7 builds `refresh_psidts` and wires it into `acquire_cookie_header`'s stored branch.
  - **No-go** → skip Task 7; the stored backend stays paste-only. Update the spec/README to say refresh is not available and the stored header lasts ~20 min. Delete `tools/spike_rotate.py`.

- [ ] **Step 4: Delete the throwaway**

```bash
rm tools/spike_rotate.py
```

---

### Task 7: `refresh_psidts` + wire into `acquire` stored branch (only if Task 6 = Go)

**Files:**
- Modify: `fastform/cookies.py`
- Test: `tests/test_cookies.py`

**Interfaces:**
- Produces: `refresh_psidts(header: str, *, connection_factory=...) -> str` — replaces every rotating cookie the response resets; leaves others intact; raises `AuthExpired` on a non-2xx/empty response.

- [ ] **Step 1: Write the failing test** (offline; inject a fake connection like `resolve.py`)

```python
class TestRefreshPsidts(unittest.TestCase):
    def _factory(self, status, set_cookies):
        class Resp:
            def __init__(s): s.status = status
            def read(s): return b""
            def getheaders(s): return [("Set-Cookie", c) for c in set_cookies]
        class Conn:
            def __init__(s, *a, **k): pass
            def request(s, *a, **k): pass
            def getresponse(s): return Resp()
            def close(s): pass
        return lambda host, timeout=15: Conn()

    def test_replaces_rotating_token(self):
        f = self._factory(200, ["__Secure-1PSIDTS=NEW; Path=/; Secure"])
        out = cookies.refresh_psidts(
            "SID=abc; __Secure-1PSIDTS=OLD", connection_factory=f)
        self.assertIn("__Secure-1PSIDTS=NEW", out)
        self.assertNotIn("OLD", out)
        self.assertIn("SID=abc", out)

    def test_non_200_raises_expired(self):
        f = self._factory(401, [])
        with self.assertRaises(cookies.AuthExpired):
            cookies.refresh_psidts("SID=abc", connection_factory=f)
```

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_cookies.TestRefreshPsidts -v`

- [ ] **Step 3: Implement** (exact cookie names/verbs per the Task 6 findings)

```python
def _default_rotate_conn(host, timeout=15):
    return http.client.HTTPSConnection(host, timeout=timeout)

def refresh_psidts(header: str, *, connection_factory=_default_rotate_conn) -> str:
    """Refresh the rotating token(s) via accounts.google.com/RotateCookies and
    splice them into `header`. Raises AuthExpired if the credential is dead."""
    conn = connection_factory("accounts.google.com")
    try:
        conn.request("POST", "/RotateCookies", body=b"",
                     headers={"Cookie": header, "User-Agent": USER_AGENT})
        resp = conn.getresponse()
        resp.read()
        if resp.status // 100 != 2:
            raise AuthExpired("stored credential rejected by RotateCookies")
        fresh = {}
        for k, v in resp.getheaders():
            if k.lower() == "set-cookie":
                name, _, rest = v.partition("=")
                fresh[name.strip()] = rest.split(";", 1)[0].strip()
    finally:
        conn.close()
    if not fresh:
        raise AuthExpired("RotateCookies returned no fresh token — re-capture from DevTools")
    pairs = []
    for item in header.split(";"):
        name = item.strip().split("=", 1)[0]
        pairs.append(f"{name}={fresh.pop(name)}" if name in fresh else item.strip())
    pairs.extend(f"{n}={v}" for n, v in fresh.items())
    return "; ".join(pairs)
```

Wire refresh into **`acquire_cookie_header`'s stored branch**, not into
`stored_header`. This keeps `stored_header` pure and offline (Task 3's tests
stay green, untouched) and confines the network call to the acquire path. Change
the Task 4 stored branch from `return stored_header()` to:

```python
    if method == "stored":
        header = stored_header()          # pure: raw pasted header
        try:
            return refresh_psidts(header)
        except AuthExpired:
            raise                          # dead credential -> caller maps to AUTH
        except OSError:
            return header                  # network hiccup -> use as-is, may be fresh enough
```

`verify_stored()` deliberately keeps using the **raw** `stored_header()` (no
refresh) — `auth-check` is testing whether the base credential is alive, not the
rotated token. No Task 3 test changes.

- [ ] **Step 4: Run — expect PASS + full suite**

Run: `python3 -m unittest discover -s tests`

- [ ] **Step 5: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "feat(cookies): refresh __Secure-*PSIDTS via RotateCookies"
```

---

### Task 8: `tools/auth-check.py` setup helper

Confirms a stored credential authenticates and prints the account — the one-time setup step for the stored backend.

**Files:**
- Create: `tools/auth-check.py`
- Test: `tests/test_auth_check.py`

**Interfaces:**
- Consumes: `cookies.verify_stored`.

- [ ] **Step 1: Write the failing test**

```python
class TestAuthCheck(unittest.TestCase):
    def test_reports_signed_in(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.verify_stored", return_value=(True, "a@b.com")), \
             contextlib.redirect_stdout(buf):
            code = auth_check.main([])
        self.assertEqual(code, 0)
        self.assertIn("a@b.com", buf.getvalue())

    def test_reports_signed_out(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.verify_stored", return_value=(False, None)), \
             contextlib.redirect_stdout(buf):
            code = auth_check.main([])
        self.assertEqual(code, int(ExitCode.AUTH))
```

(Header of the test mirrors `test_scaffold.py`: `sys.path.insert` the `tools/`
dir, `import auth_check`, `from fastform.fire import ExitCode`.)

- [ ] **Step 2: Run — expect FAIL**

Run: `python3 -m unittest tests.test_auth_check -v`

- [ ] **Step 3: Implement**

```python
"""Confirm the stored credential in config/cookies.txt authenticates."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastform import cookies                       # noqa: E402
from fastform.fire import ExitCode                 # noqa: E402

def main(argv=None) -> int:
    try:
        signed_in, email = cookies.verify_stored()
    except cookies.StoredCredentialMissing as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    if signed_in:
        print(f"OK — signed in as {email or '(email not found)'}")
        return int(ExitCode.OK)
    print("NOT SIGNED IN — the stored header does not authenticate; re-capture from DevTools.")
    return int(ExitCode.AUTH)

if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run — expect PASS**

Run: `python3 -m unittest tests.test_auth_check -v`

- [ ] **Step 5: Commit**

```bash
git add tools/auth-check.py tests/test_auth_check.py
git commit -m "feat: tools/auth-check.py stored-credential setup helper"
```

---

### Task 9: Git hygiene + templates + README

Untrack the personal answers file, ship templates, document both flows and the OS matrix.

**Files:**
- Modify: `.gitignore`
- Create: `config/cookies.txt.example`, `config/answers.toml.example`
- Modify: `config/profile.toml.example`, `README.md`
- Git: `git rm --cached config/answers.toml`

- [ ] **Step 1: Untrack the personal answers file, keep the working copy**

```bash
git mv config/answers.toml config/answers.toml.example
```

(Its current content is a generic sample — safe as a template. Users regenerate
`config/answers.toml` with `scaffold`, or `cp` the example.)

- [ ] **Step 2: Gitignore the real credential/personal files**

Append to `.gitignore`:

```gitignore
config/answers.toml
tools/spike_rotate.py
```

(`config/cookies.txt` and `config/profile.toml` are already ignored.)

- [ ] **Step 3: Add the cookies template**

`config/cookies.txt.example`:

```
# STORED CREDENTIAL — NEVER COMMIT A REAL ONE (this is config/cookies.txt).
# It is full Google account access, not just Forms. Treat it like a password.
#
# Capture (any OS): Chrome (signed in) -> open a Google Form -> DevTools ->
# Network -> click a docs.google.com request -> copy the whole "Cookie:" request
# header -> paste it into config/cookies.txt (one line). Then:
#   python3 tools/auth-check.py
# to confirm it authenticates and see which account it is.
```

- [ ] **Step 4: Add `[auth]` to the profile template**

Append to `config/profile.toml.example`:

```toml
# [auth] method selects how cookies are obtained:
#   "live"   — decrypt Chrome's store at run time (macOS/Linux only)
#   "stored" — read config/cookies.txt (any OS incl. Windows)
# Leave it unset for the platform default: live on macOS/Linux, stored on
# Windows (so on Windows you just paste config/cookies.txt — no edit here).
# [auth]
# method = "stored"
```

- [ ] **Step 5: README — OS matrix + both capture flows**

Add an "Authentication" subsection to Setup with the OS matrix table (from the
spec) and the two capture flows:
- **live (macOS/Linux):** nothing to do beyond picking a profile — the default.
- **stored (Windows, or portable/CI on any OS):** paste `config/cookies.txt` +
  run `auth-check`. State that **Windows needs no `profile.toml` edit** — unset
  method defaults to stored there; only macOS/Linux users who *want* stored set
  `method = "stored"` explicitly.

If Task 6 was No-go, state the stored header lasts ~20 min (no refresh).

- [ ] **Step 6: Verify no credential is tracked, run full suite**

```bash
git ls-files config/    # expect only *.example files
python3 -m unittest discover -s tests
```
Expected: `config/` shows only `*.example`; all tests pass.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "chore: git hygiene, config templates, and README auth docs"
```

## Self-Review

- **Spec coverage:** provider seam + `acquire_cookie_header` (T4), macOS preserved (T1), Linux backend (T2), stored paste-only (T3), refresh (T7, gated by T6 spike), caller preamble + `[auth] method` + Windows error (T4/T5), `resolve_accounts`→`[]`/`verify_stored` (T3/T5), `auth-check` (T8), git hygiene + credential definition + templates + README OS matrix (T9). ✓
- **Placeholder scan:** none — every code/test step carries real code. The one non-code task (T6) is explicitly a manual spike, not a placeholder. ✓
- **Type consistency:** `derive_key(secret, iterations)` (T1) used in T2's config; `acquire_cookie_header(profile, *, method, platform)` (T4) called by T5; `verify_stored()->(bool, str|None)` (T3) used by T8; `stored_header(path, *, refresh)` (T3→T7) — refresh param added in T7 with T3 tests kept green. ✓
- **Ordering:** backends (T1–T3) → dispatcher (T4) → callers (T5) → spike (T6) → refresh (T7) → tool (T8) → hygiene (T9). Everything except T7 ships regardless of the spike. ✓
