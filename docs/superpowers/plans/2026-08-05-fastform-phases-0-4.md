# FastForm Phases 0–4 Implementation Plan

> **Update (2026-08-11):** This plan is **complete** — Phases 0–4 shipped, and
> so did Phases 5–6 under later plans (`race`, `calibrate`, `probe`, `scaffold`,
> `dryrun`). Do not re-execute it; `README.md` Status is the authoritative list
> of what exists.
>
> Its "What this plan does not build" section has since gone stale: `forms.gle`
> short-link resolution shipped in `resolve.py` and is applied by every
> URL-taking entrypoint, `calibrate` and experiments E7–E8 are built, and `race`
> supplies the Phase 6 retry discipline once earmarked for `strategy.py`.
> **Phase 7 (the daemon — `intake.py`, `tui.py`, `daemon.py`, `ARMED_HOLDING`)
> will not be built**, and experiment **E6** closes with it — see
> `docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`. Still
> genuinely open: E9 (connection survival over hours) and Phase 8 rehearsals.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a hand-run tool that takes a Google Form URL, parses its structure, fills it from a prepared answer bank, submits it in a single authenticated POST, and reports what happened.

**Architecture:** Pure-function pipeline with a thin CLI over it — `parse` (HTML → `FormSpec`), `match` (`FormSpec` + answer bank → `FilledForm`), `compile` (`FilledForm` → `RequestBlob`), `transport` (warm connection, send), `classify` (response bytes → `Outcome`). Every stage is independently testable with no network. The CLI wires them together and is the only place that touches both the network and the domain types.

**Tech Stack:** Python 3.14 (3.11+ required for `tomllib`), stdlib only. Tests via `unittest`. No pytest, no requests, no Playwright.

**Source spec:** `docs/superpowers/specs/2026-08-05-fastform-design.md`

## Global Constraints

- **Stdlib only.** No third-party packages in `fastform/`. If a task seems to need one, stop and raise it.
- **Python 3.11+** (`tomllib`). Development target is 3.14.6.
- **Test runner:** `python3 -m unittest discover -s tests -v` from the repo root.
- **No network in unit tests.** Network verification is done by explicit manual commands with stated expected output.
- **`config/cookies.txt` is never committed.** It goes in `.gitignore` in Task 1.
- **Repo root:** `/Users/supa/projects/active/fastform`. All paths below are relative to it.
- **Scope:** This plan covers spec Phases 0–4 only. Phase 5 (calibration) and beyond require measurements that do not exist yet and get their own plan.

## Scope Note

Two deliberate deviations from the spec, both to avoid speculative work:

1. **Cookies are captured manually** from Chrome DevTools into `config/cookies.txt`, not decrypted from Chrome's SQLite store. Decryption needs AES, which needs a dependency or an `openssl` subprocess, and Google session cookies last months. Automating this is deferred until it proves annoying.
2. **`RequestBlob` holds an encoded body string plus a headers dict**, not raw socket bytes. The costly part (URL-encoding the payload) still happens at arm time. Header serialization by `http.client` is microseconds. Spec experiment E7 decides whether raw-byte serialization is worth building.

---

### Task 1: Scaffold the repo and create test form F1

**Files:**
- Create: `.gitignore`
- Create: `fastform/__init__.py`
- Create: `tests/__init__.py`
- Create: `config/answers.toml`
- Create: `config/cookies.txt` (untracked)
- Create: `fixtures/README.md`

**Interfaces:**
- Consumes: nothing
- Produces: the package layout every later task imports from, and the F1 test form that Task 3's gate test targets.

- [ ] **Step 1: Create the directory layout**

```bash
cd /Users/supa/projects/active/fastform
mkdir -p fastform tests config fixtures
touch fastform/__init__.py tests/__init__.py
```

- [ ] **Step 2: Write `.gitignore`**

Create `.gitignore`:

```
config/cookies.txt
__pycache__/
*.pyc
.DS_Store
```

- [ ] **Step 3: Create test form F1 in Google Forms**

This is manual work in a browser. Go to https://forms.google.com and create a form with these exact properties:

- Title: `FastForm F1`
- Settings → Responses → **Collect email addresses: Verified**
- Settings → Responses → **Limit to 1 response: OFF**
- One section only.
- Three questions, all **Short answer**, all **Required**:
  1. `What is your full name?`
  2. `What is your email address?`
  3. `What is your phone number?`

**Why these two settings matter.** "Verified" is what forces sign-in, so the
authenticated POST path actually gets exercised — and unlike "Responder input"
it does not add a question we would have to answer, because Google fills the
address from the session. Limit-to-one stays **off** so F1 remains submittable
for the whole plan; Tasks 3, 8, 9, and 11 all submit to it repeatedly. Task 9
turns limit-to-one on temporarily, at the one point where it is needed.

Click **Send** → link icon → copy the URL. Save it somewhere you can paste later; it looks like `https://docs.google.com/forms/d/e/<LONG_ID>/viewform`.

- [ ] **Step 3a: Confirm the form really does require sign-in**

Open the F1 URL in a **private/incognito window**.

Expected: Google asks you to sign in before showing the form. If the form
renders without asking, "Verified" did not take effect — go back to
Settings → Responses and set it. Everything downstream assumes an authenticated
form, and a form that does not need auth would let the whole plan pass while
proving nothing.

- [ ] **Step 4: Submit F1 once by hand and capture the request**

Open the F1 URL in Chrome, signed into the Google account you will compete with.

1. Open DevTools (Cmd+Opt+I) → **Network** tab.
2. Check **Preserve log**.
3. Fill in the three answers and click Submit.
4. In the Network list, find the request named `formResponse` (method POST).
5. Right-click it → **Copy** → **Copy as cURL**.
6. Paste into `fixtures/f1-manual-submit.curl.txt`.

This file is the ground truth Task 8 diffs against. It contains your cookies, so add it to `.gitignore`:

```bash
echo "fixtures/*.curl.txt" >> .gitignore
```

- [ ] **Step 5: Capture your cookie header**

In the same DevTools Network panel, click the `formResponse` request → **Headers** → **Request Headers** → find `Cookie:`. Copy the entire value (it is long).

Write it to `config/cookies.txt` as a single line, **value only — do not include the leading `Cookie:`**. The Python loader in Task 2 strips that prefix as a safety net, but the shell `curl` in the next step does not, and a doubled `Cookie: Cookie:` header silently produces a signed-out page.

- [ ] **Step 6: Save the form page HTML as a fixture**

```bash
curl -s -H "Cookie: $(cat config/cookies.txt)" \
  '<PASTE_YOUR_F1_VIEWFORM_URL_HERE>' > fixtures/f1-viewform.html
wc -c fixtures/f1-viewform.html
```

Expected: a byte count in the tens of thousands (typically 50,000–200,000). If it is under 5,000 you got a sign-in redirect page instead — recheck the cookie.

Verify the form data is present:

```bash
grep -c FB_PUBLIC_LOAD_DATA_ fixtures/f1-viewform.html
```

Expected: `1`

- [ ] **Step 7: Write `fixtures/README.md`**

```markdown
# Fixtures

Captured artifacts used as test data. Nothing here is generated by code.

- `f1-viewform.html` — F1 form page, signed in. Input for parse tests.
- `f1-manual-submit.curl.txt` — DevTools "copy as cURL" of a real manual
  submission to F1. Ground truth for the Task 8 request diff. Untracked:
  contains cookies.

Response fixtures (`resp-*.bin`) are captured in Task 9.
```

- [ ] **Step 8: Write a starter `config/answers.toml`**

Use values matching what you typed into F1 in Step 4, so later tasks can assert against them.

```toml
# Answer bank. Each entry matches a question by text and supplies a value.
#   match — list of phrases; scored against question text (see fastform/match.py)
#   regex — optional; a hit here is an exact match, outranking everything
#   value — what gets submitted

[[answer]]
match = ["full name", "your name", "name"]
value = "Test Person"

[[answer]]
match = ["email address", "email"]
regex = "e-?mail"
value = "test@example.com"

[[answer]]
match = ["phone number", "phone", "mobile"]
value = "0800000000"
```

- [ ] **Step 9: Commit**

```bash
git add .gitignore fastform/ tests/ config/answers.toml fixtures/README.md
git commit -m "Scaffold package layout and answer bank"
```

Confirm `config/cookies.txt` and `fixtures/*.curl.txt` are NOT in the commit:

```bash
git show --stat --name-only HEAD
```

Expected: no `cookies.txt`, no `.curl.txt`.

---

### Task 2: Cookie loading and freshness check

**Files:**
- Create: `fastform/cookies.py`
- Create: `tests/test_cookies.py`

**Interfaces:**
- Consumes: `config/cookies.txt` from Task 1.
- Produces:
  - `load(path: Path | None = None) -> str` — returns a bare cookie header value.
  - `verify(cookie_header: str) -> tuple[bool, str | None]` — `(signed_in, email_or_none)`. Network call.
  - `USER_AGENT: str` — the UA string every later task sends.

- [ ] **Step 1: Write the failing test**

Create `tests/test_cookies.py`:

```python
import tempfile
import unittest
from pathlib import Path

from fastform import cookies


class TestLoad(unittest.TestCase):
    def _write(self, text):
        tmp = Path(tempfile.mkdtemp()) / "cookies.txt"
        tmp.write_text(text, encoding="utf-8")
        return tmp

    def test_returns_bare_value(self):
        path = self._write("SID=abc; HSID=def\n")
        self.assertEqual(cookies.load(path), "SID=abc; HSID=def")

    def test_strips_cookie_prefix(self):
        path = self._write("Cookie: SID=abc; HSID=def")
        self.assertEqual(cookies.load(path), "SID=abc; HSID=def")

    def test_strips_lowercase_prefix(self):
        path = self._write("cookie: SID=abc")
        self.assertEqual(cookies.load(path), "SID=abc")

    def test_empty_file_raises(self):
        path = self._write("   \n")
        with self.assertRaises(ValueError):
            cookies.load(path)

    def test_missing_file_raises(self):
        path = Path(tempfile.mkdtemp()) / "nope.txt"
        with self.assertRaises(FileNotFoundError):
            cookies.load(path)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
cd /Users/supa/projects/active/fastform
python3 -m unittest tests.test_cookies -v
```

Expected: `ModuleNotFoundError: No module named 'fastform.cookies'`

- [ ] **Step 3: Write the implementation**

Create `fastform/cookies.py`:

```python
"""Load a Cookie header captured from Chrome DevTools and check it still authenticates.

Cookies are captured by hand rather than decrypted out of Chrome's SQLite
store: decryption needs AES (a dependency), and Google session cookies last
months. See the plan's Scope Note.
"""

import http.client
import re
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "cookies.txt"

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def load(path: Path | None = None) -> str:
    """Return the bare Cookie header value, with any 'Cookie:' prefix removed."""
    path = path or DEFAULT_PATH
    raw = path.read_text(encoding="utf-8").strip()
    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()
    if not raw:
        raise ValueError(f"{path} is empty — paste a Cookie header into it")
    return raw


def verify(cookie_header: str) -> tuple[bool, str | None]:
    """GET a signed-in-only page. Returns (signed_in, email_if_found).

    Signed-out sessions get redirected to accounts.google.com, which is a
    structural signal and does not depend on the account's UI language.
    """
    conn = http.client.HTTPSConnection("docs.google.com", timeout=15)
    try:
        conn.request(
            "GET",
            "/forms/u/0/",
            headers={"Cookie": cookie_header, "User-Agent": USER_AGENT},
        )
        resp = conn.getresponse()
        location = resp.getheader("Location") or ""
        body = resp.read()
    finally:
        conn.close()

    if resp.status in (301, 302, 303, 307, 308) and "accounts.google.com" in location:
        return False, None
    if resp.status != 200:
        return False, None

    match = _EMAIL_RE.search(body.decode("utf-8", "replace"))
    return True, match.group(0) if match else None
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
python3 -m unittest tests.test_cookies -v
```

Expected: `Ran 5 tests` … `OK`

- [ ] **Step 5: Manually verify the cookie actually works**

```bash
python3 -c "
from fastform import cookies
c = cookies.load()
print(cookies.verify(c))
"
```

Expected: `(True, 'your.email@gmail.com')` — or `(True, None)` if no email appears in the page, which is still a pass.

If you get `(False, None)`: the cookie is stale or was copied incompletely. Redo Task 1 Step 5. **Do not continue until this returns `True`.**

- [ ] **Step 6: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "Add cookie loading and freshness check"
```

---

### Task 2b: Read cookies live from Chrome's cookie store

**Files:**
- Modify: `fastform/cookies.py`
- Modify: `tests/test_cookies.py`

**Interfaces:**
- Consumes: nothing new.
- Produces:
  - `ChromeProfile` dataclass: `name: str`, `path: Path`, `google_cookies: int`
  - `list_profiles() -> list[ChromeProfile]`
  - `keychain_secret() -> str`
  - `derive_key(secret: str) -> bytes`
  - `decrypt_value(blob: bytes, key: bytes) -> str | None`
  - `cookie_header_from_chrome(profile: str | None = None) -> str`
  - `ChromeCookieError` exception
  - existing `load()`, `verify()`, `USER_AGENT` stay as they are

**Why this task exists.** Task 2 reads a Cookie header captured by hand. Measurement showed such a header authenticates for roughly seven minutes and is dead across all of Google within twenty: Chrome continuously rotates `__Secure-1PSIDTS`, and once it does, the captured value stops working. A static header cannot support a boot-time check hours early, cannot support `ARMED_HOLDING`, and barely supports a hand-run tool. `load()` survives only as a manual override.

**Every mechanism below was verified end to end on this machine** — 91/91 Google cookies decrypted, and the resulting header authenticated against a real form. Zero Python dependencies.

- Keychain secret: `security find-generic-password -w -s "Chrome Safe Storage"`
- Key: `PBKDF2-HMAC-SHA1(secret, b"saltysalt", 1003, dklen=16)` — `hashlib`, stdlib
- Cipher: AES-128-CBC, IV of sixteen spaces, values prefixed `v10`/`v11`. No stdlib AES, so shell out to `openssl enc -d -aes-128-cbc -K <hex> -iv <hex> -nopad`
- Strip PKCS7 padding, then strip a 32-byte domain-hash prefix if present (newer Chrome adds one; detect by the first 32 bytes not being printable ASCII)
- Chrome holds a lock on the live DB — copy it before opening
- Filter `host_key IN ('.google.com', 'docs.google.com', '.docs.google.com')`; this machine had 91 Google cookies but only 24 relevant ones, and each decrypt is a subprocess fork, so filtering first roughly quarters the cost

**Profiles matter.** This machine has two signed-in Chrome profiles on different Google accounts (`Profile 1` and `Profile 5`). Picking the wrong one submits as the wrong person. `list_profiles()` exists so the operator can see the choice.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_cookies.py`:

```python
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastform import cookies


class TestDeriveKey(unittest.TestCase):
    def test_key_is_16_bytes(self):
        self.assertEqual(len(cookies.derive_key("abc")), 16)

    def test_deterministic(self):
        self.assertEqual(cookies.derive_key("abc"), cookies.derive_key("abc"))

    def test_differs_per_secret(self):
        self.assertNotEqual(cookies.derive_key("abc"), cookies.derive_key("abd"))


class TestDecryptValue(unittest.TestCase):
    """Round-trip against openssl so the test proves the real cipher path."""

    KEY = cookies.derive_key("test-secret")

    def _encrypt(self, plaintext: bytes) -> bytes:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc", "-K", self.KEY.hex(),
             "-iv", (b" " * 16).hex()],
            input=plaintext, capture_output=True, check=True,
        )
        return b"v10" + proc.stdout

    def test_round_trip(self):
        blob = self._encrypt(b"SID=hello-world")
        self.assertEqual(cookies.decrypt_value(blob, self.KEY), "SID=hello-world")

    def test_unencrypted_blob_returns_none(self):
        self.assertIsNone(cookies.decrypt_value(b"plaintext", self.KEY))

    def test_empty_blob_returns_none(self):
        self.assertIsNone(cookies.decrypt_value(b"", self.KEY))

    def test_wrong_key_does_not_raise(self):
        blob = self._encrypt(b"SID=hello-world")
        other = cookies.derive_key("different")
        result = cookies.decrypt_value(blob, other)
        self.assertNotEqual(result, "SID=hello-world")


class TestListProfiles(unittest.TestCase):
    def _profile_dir(self, name, rows):
        root = Path(tempfile.mkdtemp())
        prof = root / name
        prof.mkdir()
        con = sqlite3.connect(prof / "Cookies")
        con.execute(
            "CREATE TABLE cookies (host_key TEXT, name TEXT, encrypted_value BLOB)"
        )
        con.executemany("INSERT INTO cookies VALUES (?,?,?)", rows)
        con.commit()
        con.close()
        return root

    def test_counts_google_cookies(self):
        root = self._profile_dir(
            "Profile 1",
            [(".google.com", "SID", b"v10x"), ("example.com", "other", b"v10y")],
        )
        profiles = cookies.list_profiles(root)
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0].name, "Profile 1")
        self.assertEqual(profiles[0].google_cookies, 1)

    def test_skips_profiles_without_a_cookie_db(self):
        root = Path(tempfile.mkdtemp())
        (root / "Profile 9").mkdir()
        self.assertEqual(cookies.list_profiles(root), [])

    def test_missing_root_returns_empty(self):
        self.assertEqual(
            cookies.list_profiles(Path(tempfile.mkdtemp()) / "nope"), []
        )
```

- [ ] **Step 2: Run to verify they fail**

```bash
cd /Users/supa/projects/active/fastform
python3 -m unittest tests.test_cookies -v
```

Expected: `AttributeError: module 'fastform.cookies' has no attribute 'derive_key'`

- [ ] **Step 3: Write the implementation**

Append to `fastform/cookies.py`:

```python
import hashlib
import shutil
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass

#: Chrome's macOS cookie encryption, all constants fixed by Chromium itself.
_SALT = b"saltysalt"
_ITERATIONS = 1003
_KEY_LENGTH = 16
_IV = b" " * 16
_ENCRYPTED_PREFIXES = (b"v10", b"v11")

#: Only these host_keys are sent to docs.google.com. Filtering here matters:
#: each value costs one openssl fork, and this cuts ~91 cookies down to ~24.
_GOOGLE_HOSTS = (".google.com", "docs.google.com", ".docs.google.com")

CHROME_ROOT = Path.home() / "Library/Application Support/Google/Chrome"


class ChromeCookieError(Exception):
    """Chrome's cookie store could not be read or decrypted."""


@dataclass
class ChromeProfile:
    name: str
    path: Path
    google_cookies: int


def keychain_secret() -> str:
    """Chrome's encryption password, stored in the login Keychain.

    macOS may prompt for permission the first time. That prompt is the reason
    this is worth doing well before the event rather than during it.
    """
    proc = subprocess.run(
        ["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage"],
        capture_output=True, text=True, timeout=30,
    )
    if proc.returncode != 0:
        raise ChromeCookieError(
            f"could not read Chrome Safe Storage from Keychain: {proc.stderr.strip()}"
        )
    return proc.stdout.strip()


def derive_key(secret: str) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha1", secret.encode(), _SALT, _ITERATIONS, _KEY_LENGTH
    )


def decrypt_value(blob: bytes, key: bytes) -> str | None:
    """Decrypt one cookie value. Returns None for anything not v10/v11.

    Python has no stdlib AES, so this shells out to openssl rather than taking
    a dependency. -nopad is required because we strip PKCS7 ourselves; letting
    openssl do it makes a wrong key raise instead of returning garbage.
    """
    if not blob or blob[:3] not in _ENCRYPTED_PREFIXES:
        return None
    proc = subprocess.run(
        ["openssl", "enc", "-d", "-aes-128-cbc",
         "-K", key.hex(), "-iv", _IV.hex(), "-nopad"],
        input=blob[3:], capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    out = proc.stdout
    pad = out[-1]
    if 1 <= pad <= 16:
        out = out[:-pad]
    # Chrome >= v24 prefixes 32 bytes of domain hash before the value.
    if len(out) > 32 and not re.fullmatch(rb"[\x20-\x7e]*", out[:32]):
        out = out[32:]
    return out.decode("utf-8", "replace")


def _read_cookies(db_path: Path) -> list[tuple[str, bytes]]:
    """Copy first — Chrome holds a lock on the live database."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "Cookies"
        shutil.copy(db_path, copy)
        con = sqlite3.connect(copy)
        try:
            placeholders = ",".join("?" * len(_GOOGLE_HOSTS))
            return con.execute(
                f"SELECT name, encrypted_value FROM cookies "
                f"WHERE host_key IN ({placeholders})", _GOOGLE_HOSTS
            ).fetchall()
        finally:
            con.close()


def list_profiles(root: Path | None = None) -> list[ChromeProfile]:
    """Every Chrome profile holding Google cookies, most cookies first.

    Profiles matter: a machine can have several signed into different accounts,
    and the wrong one submits as the wrong person.
    """
    root = root or CHROME_ROOT
    if not root.is_dir():
        return []
    found = []
    for child in sorted(root.iterdir()):
        db = child / "Cookies"
        if not db.is_file():
            continue
        try:
            count = len(_read_cookies(db))
        except (sqlite3.Error, OSError):
            continue
        if count:
            found.append(ChromeProfile(child.name, child, count))
    return sorted(found, key=lambda p: -p.google_cookies)


def cookie_header_from_chrome(profile: str | None = None) -> str:
    """Build a Cookie header from Chrome's live store.

    Read at call time, never cached: Chrome rotates __Secure-1PSIDTS
    continuously, and a header captured twenty minutes ago no longer
    authenticates anywhere on Google.
    """
    profiles = list_profiles()
    if not profiles:
        raise ChromeCookieError(f"no Chrome profile with Google cookies under {CHROME_ROOT}")
    if profile:
        chosen = next((p for p in profiles if p.name == profile), None)
        if chosen is None:
            names = ", ".join(p.name for p in profiles)
            raise ChromeCookieError(f"no profile named {profile!r}; found: {names}")
    else:
        chosen = profiles[0]

    key = derive_key(keychain_secret())
    jar: dict[str, str] = {}
    for name, blob in _read_cookies(chosen.path / "Cookies"):
        value = decrypt_value(blob, key)
        if value is not None:
            jar.setdefault(name, value)
    if not jar:
        raise ChromeCookieError(f"decrypted no cookies from profile {chosen.name!r}")
    return "; ".join(f"{k}={v}" for k, v in jar.items())
```

- [ ] **Step 4: Run the tests**

```bash
python3 -m unittest tests.test_cookies -v
```

Expected: all tests pass, old and new.

- [ ] **Step 5: Verify against the real Chrome store**

```bash
python3 -c "
from fastform import cookies
for p in cookies.list_profiles():
    print(f'{p.name:12} {p.google_cookies} google cookies')
h = cookies.cookie_header_from_chrome()
print(f'header: {len(h)} chars, {h.count(\"=\")} cookies')
print('authenticates:', cookies.verify(h))
"
```

Expected: at least one profile listed, a header of a couple of thousand characters, and `verify` returning `(True, ...)`.

macOS may show a Keychain prompt on first run — approve it. That prompt is exactly why this must be exercised well before the event.

- [ ] **Step 6: Commit**

```bash
git add fastform/cookies.py tests/test_cookies.py
git commit -m "Read cookies live from Chrome's store"
```

---

### Task 3: E1 gate — prove a cookie-only POST records a response

**Files:**
- Create: `tools/e1_gate.py`

**Interfaces:**
- Consumes: `fastform.cookies.load`, `fastform.cookies.USER_AGENT` from Task 2.
- Produces: a yes/no answer to whether the entire design is viable. No code downstream depends on this file.

This task is a spike, not a component. It is deliberately hardcoded and throwaway. **If it fails, stop the project and re-plan** — every later task assumes it passed.

- [ ] **Step 1: Read the entry IDs out of your captured cURL**

```bash
grep -o 'entry\.[0-9]*' fixtures/f1-manual-submit.curl.txt | sort -u
```

Expected: three lines, e.g. `entry.1234567890`, `entry.987654321`, `entry.55555555`.

Also get the form action path:

```bash
grep -o '/forms/d/e/[^/]*/formResponse' fixtures/f1-manual-submit.curl.txt | head -1
```

Expected: one path like `/forms/d/e/1FAIpQLS.../formResponse`

- [ ] **Step 2: Write the spike**

Create `tools/e1_gate.py`, substituting the four values you just found:

```python
"""E1: does a cookie-only POST record a response? Spike — hardcoded on purpose.

Run once. If this does not record a row in F1's response sheet, the whole
direct-POST design is wrong and the plan must be revisited.
"""

import http.client
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import cookies  # noqa: E402

ACTION_PATH = "/forms/d/e/REPLACE_WITH_YOUR_FORM_ID/formResponse"
FIELDS = [
    ("entry.REPLACE_NAME_ID", "E1 Gate Test"),
    ("entry.REPLACE_EMAIL_ID", "e1@example.com"),
    ("entry.REPLACE_PHONE_ID", "0800000000"),
    ("fvv", "1"),
    ("pageHistory", "0"),
    ("fbzx", "-1234567890123456789"),
    ("submissionTimestamp", "-1"),
]


def main() -> int:
    cookie = cookies.load()
    body = urllib.parse.urlencode(FIELDS, encoding="utf-8")

    conn = http.client.HTTPSConnection("docs.google.com", timeout=15)
    try:
        conn.request(
            "POST",
            ACTION_PATH,
            body=body,
            headers={
                "Cookie": cookie,
                "User-Agent": cookies.USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": "https://docs.google.com" + ACTION_PATH.replace(
                    "/formResponse", "/viewform"
                ),
            },
        )
        resp = conn.getresponse()
        payload = resp.read()
    finally:
        conn.close()

    print(f"status={resp.status}")
    print(f"location={resp.getheader('Location')}")
    print(f"bytes={len(payload)}")
    Path("fixtures/resp-e1.bin").write_bytes(payload)
    print("body written to fixtures/resp-e1.bin")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 3: Run it**

```bash
cd /Users/supa/projects/active/fastform
python3 tools/e1_gate.py
```

Expected: `status=200` and a non-trivial byte count. A `status=302` with a `location` on `accounts.google.com` means the cookie is not being accepted.

- [ ] **Step 4: Check the response sheet — this is the actual gate**

Open F1 in Google Forms → **Responses** tab.

F1 has limit-to-one **off**, so this is a second row alongside the manual
submission from Task 1 — that is expected, and it is why limit-to-one is off.

**PASS:** a new row appeared containing `E1 Gate Test`. The design is viable. Continue.

**FAIL:** no new row. Stop here. Capture what you can and re-plan:

```bash
head -c 2000 fixtures/resp-e1.bin
```

Compare the request in `tools/e1_gate.py` against `fixtures/f1-manual-submit.curl.txt` field by field — the cURL contains something the spike is missing. Common culprits are additional `entry.*_sentinel` fields, a `draftResponse` parameter, or a required header. Do not proceed to Task 4 until a row appears.

- [ ] **Step 5: Commit**

```bash
git add tools/e1_gate.py
git commit -m "Add E1 gate spike: cookie-only POST records a response"
```

---

### Task 4: Create test forms F3 and F4

**Files:**
- Modify: `fixtures/README.md`
- Create: `fixtures/f3-viewform.html`
- Create: `fixtures/f4-viewform.html`

**Interfaces:**
- Consumes: nothing in code.
- Produces: the multi-section and validation fixtures Tasks 5 and 9 test against.

Deferred until now on purpose: if Task 3 had failed, these forms would have been wasted effort.

The spec's test bed pairs F1 (limit-to-one ON) with F2 (limit-to-one OFF).
This plan inverts that: F1 runs with limit-to-one **off** so it stays
submittable throughout, and Task 9 flips it on for one capture. That makes a
separate always-off F2 redundant here. The permanently-ON variant the spec calls
F1 is what Phase 5 will need, for E3's comparison of overwrite behavior with the
setting on versus off — it gets created in that plan.

**Both forms below use Settings → Responses → Collect email addresses: Verified**, for the same reason F1 does — it forces sign-in without adding a question.

- [ ] **Step 1: Create F3 — multi-section, mixed types**

Title `FastForm F3`. Collect email addresses: **Verified**. Limit to 1 response: **OFF**. Three sections:

**Section 1:**
- `What is your full name?` — Short answer, Required
- `Tell us about yourself` — Paragraph, Optional

**Section 2:**
- `Which city?` — Multiple choice, Required. Options: `Bangkok`, `Chiang Mai`, `Phuket`, plus **Other**
- `Pick your sizes` — Checkboxes, Optional. Options: `Small`, `Medium`, `Large`
- `Choose a department` — Dropdown, Required. Options: `Engineering`, `Design`, `Sales`

**Section 3:**
- `Rate your confidence` — Linear scale 1–5, Required
- `Preferred date` — Date, Optional
- `Preferred time` — Time, Optional

Save its viewform URL.

- [ ] **Step 2: Create F4 — validation and a file upload**

Title `FastForm F4`. Collect email addresses: **Verified**. One section:

- `Numeric code` — Short answer, Required, Response validation → Number → Between → `1000` and `9999`
- `Contact email` — Short answer, Required, Response validation → Text → Email address
- `Upload your entry` — **File upload**, Optional

Save its viewform URL.

- [ ] **Step 3: Capture F3 and F4 page fixtures**

```bash
cd /Users/supa/projects/active/fastform
curl -s -H "Cookie: $(cat config/cookies.txt)" '<F3_VIEWFORM_URL>' > fixtures/f3-viewform.html
curl -s -H "Cookie: $(cat config/cookies.txt)" '<F4_VIEWFORM_URL>' > fixtures/f4-viewform.html
grep -c FB_PUBLIC_LOAD_DATA_ fixtures/f3-viewform.html fixtures/f4-viewform.html
```

Expected: `fixtures/f3-viewform.html:1` and `fixtures/f4-viewform.html:1`

- [ ] **Step 4: Record the URLs**

Append to `fixtures/README.md`:

```markdown

## Test forms

All require sign-in via Collect email addresses → Verified.

| Form | Purpose | URL |
|------|---------|-----|
| F1 | 3 required short answers; limit-to-1 OFF (temporarily ON in Task 9) | <F1_URL> |
| F3 | 3 sections, mixed question types | <F3_URL> |
| F4 | validation rules + file upload | <F4_URL> |

- `f3-viewform.html` — multi-section fixture for parse tests.
- `f4-viewform.html` — validation and file-upload fixture for blocker detection.
```

- [ ] **Step 5: Commit**

```bash
git add fixtures/README.md fixtures/f1-viewform.html fixtures/f3-viewform.html fixtures/f4-viewform.html
git commit -m "Add test forms F3-F4 and page fixtures"
```

---

### Task 5: Parse form structure

**Files:**
- Create: `fastform/parse.py`
- Create: `tests/test_parse.py`

**Interfaces:**
- Consumes: fixtures from Tasks 1 and 4.
- Produces:
  - `Question` dataclass: `entry_id: str`, `text: str`, `type: int`, `required: bool`, `options: list[str]`
  - `FormSpec` dataclass: `form_id: str`, `action_path: str`, `page_count: int`, `questions: list[Question]`, `hidden: dict[str, str]`; properties `page_history: str`, `blockers: list[Question]`
  - `requires_sign_in(html: bytes) -> bool`
  - `signed_in_email(html: bytes) -> str | None`
  - `hidden_inputs(html: bytes) -> dict[str, str]`
  - `parse(html: bytes, url: str) -> FormSpec`
  - `form_id_from_url(url: str) -> str`
  - `NotParseable` exception
  - `BLOCKER_TYPES: frozenset[int]` and `CHOICE_TYPES: frozenset[int]` — Task 6 imports both by name
  - `TYPE_SHORT_ANSWER`, `TYPE_PARAGRAPH`, `TYPE_MULTIPLE_CHOICE`, `TYPE_DROPDOWN`, `TYPE_CHECKBOXES`, `TYPE_LINEAR_SCALE`, `TYPE_GRID`, `TYPE_SECTION`, `TYPE_DATE`, `TYPE_TIME`, `TYPE_FILE_UPLOAD`

**The index positions inside `FB_PUBLIC_LOAD_DATA_` are verified** against the real F1 fixture: `item[1]` = title, `item[3]` = type, `item[4][0][0]` = entry id, `item[4][0][1]` = options, `item[4][0][2]` = required. Step 1 re-confirms them against your own capture.

**Three facts established empirically during the E1 gate, which this task must encode:**

1. **A signed-out page still contains the full question structure.** Google Forms does not redirect for a sign-in-required form — it returns HTTP 200 with `FB_PUBLIC_LOAD_DATA_` intact and the inputs disabled. So parsing succeeding proves nothing about being authenticated, and `requires_sign_in()` exists to catch that before a wasted POST.
2. **The signals are HTML attributes, not text.** `data-sign-in-to-continue="true"` appears only when signed out; `data-user-email-address="…"` carries the account identity when signed in and is empty otherwise. Attributes are locale-independent, which matters — the account under test renders in Thai.
3. **The POST needs `token` and `tag`, which live in hidden inputs** and change on every page load. Their values are **HTML-escaped in the page** and must be unescaped, or the POST returns 400 despite having the right field names.

- [ ] **Step 1: Inspect the real structure first**

```bash
cd /Users/supa/projects/active/fastform
python3 - <<'PY'
import json, re
html = open("fixtures/f1-viewform.html", "rb").read()
m = re.search(rb"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.*?\]);\s*</script>", html, re.S)
print("matched:", bool(m))
data = json.loads(m.group(1))
print("top-level length:", len(data))
items = data[1][1]
print("item count:", len(items))
for it in items:
    print(json.dumps(it)[:220])
PY
```

Expected: three items printed, each containing one of your F1 question texts, and each containing a nine- or ten-digit number that matches an `entry.*` ID from Task 3 Step 1.

Note for each item which position holds the title, which holds the type, and where the entry ID and required flag sit. The code below assumes `item[1]` = title, `item[3]` = type, `item[4][0][0]` = entry id, `item[4][0][1]` = options, `item[4][0][2]` = required.

- [ ] **Step 2: Write the failing test**

Create `tests/test_parse.py`:

```python
import unittest
from pathlib import Path

from fastform import parse

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

F1_URL = "https://docs.google.com/forms/d/e/FAKEID123/viewform"


class TestFormIdFromUrl(unittest.TestCase):
    def test_extracts_published_id(self):
        self.assertEqual(
            parse.form_id_from_url(
                "https://docs.google.com/forms/d/e/1FAIpQLSabc/viewform?usp=sf_link"
            ),
            "1FAIpQLSabc",
        )

    def test_rejects_non_form_url(self):
        with self.assertRaises(ValueError):
            parse.form_id_from_url("https://example.com/hello")


class TestParseF1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (FIXTURES / "f1-viewform.html").read_bytes()
        cls.spec = parse.parse(html, F1_URL)

    def test_finds_three_questions(self):
        self.assertEqual(len(self.spec.questions), 3)

    def test_question_text_is_readable(self):
        texts = [q.text for q in self.spec.questions]
        self.assertIn("What is your full name?", texts)

    def test_entry_ids_are_numeric_strings(self):
        for q in self.spec.questions:
            self.assertTrue(q.entry_id.isdigit(), q.entry_id)

    def test_all_required(self):
        self.assertTrue(all(q.required for q in self.spec.questions))

    def test_single_page(self):
        self.assertEqual(self.spec.page_count, 1)
        self.assertEqual(self.spec.page_history, "0")

    def test_action_path(self):
        self.assertEqual(
            self.spec.action_path, "/forms/d/e/FAKEID123/formResponse"
        )

    def test_no_blockers(self):
        self.assertEqual(self.spec.blockers, [])

    def test_hidden_inputs_carry_token_and_tag(self):
        self.assertIn("token", self.spec.hidden)
        self.assertIn("tag", self.spec.hidden)
        self.assertTrue(self.spec.hidden["token"])

    def test_hidden_values_are_html_unescaped(self):
        # partialResponse holds JSON, so it contains quotes that the page
        # escapes as &quot;. Leaving them escaped 400s the POST.
        self.assertNotIn("&quot;", self.spec.hidden.get("partialResponse", ""))


class TestSignInDetection(unittest.TestCase):
    """Google Forms returns 200 for a signed-out sign-in-required form, with the
    question structure fully present. Only an attribute distinguishes the two."""

    SIGNED_OUT = b'<div data-sign-in-to-continue="true" data-user-email-address=""></div>'
    SIGNED_IN = b'<div data-user-email-address="someone@example.com"></div>'

    def test_detects_signed_out(self):
        self.assertTrue(parse.requires_sign_in(self.SIGNED_OUT))

    def test_detects_signed_in(self):
        self.assertFalse(parse.requires_sign_in(self.SIGNED_IN))

    def test_extracts_email_when_signed_in(self):
        self.assertEqual(
            parse.signed_in_email(self.SIGNED_IN), "someone@example.com"
        )

    def test_no_email_when_signed_out(self):
        self.assertIsNone(parse.signed_in_email(self.SIGNED_OUT))


class TestHiddenInputs(unittest.TestCase):
    def test_unescapes_values(self):
        html = b'<input type="hidden" name="x" value="a&quot;b&amp;c">'
        self.assertEqual(parse.hidden_inputs(html), {"x": 'a"b&c'})

    def test_ignores_non_hidden_inputs(self):
        html = b'<input type="text" name="visible" value="v">'
        self.assertEqual(parse.hidden_inputs(html), {})


class TestParseF3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (FIXTURES / "f3-viewform.html").read_bytes()
        cls.spec = parse.parse(html, F1_URL)

    def test_three_pages(self):
        self.assertEqual(self.spec.page_count, 3)
        self.assertEqual(self.spec.page_history, "0,1,2")

    def test_choice_options_captured(self):
        city = next(q for q in self.spec.questions if "city" in q.text.lower())
        self.assertIn("Bangkok", city.options)
        self.assertIn("Chiang Mai", city.options)

    def test_optional_question_detected(self):
        optional = [q for q in self.spec.questions if not q.required]
        self.assertTrue(optional, "expected at least one optional question")


class TestParseF4(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (FIXTURES / "f4-viewform.html").read_bytes()
        cls.spec = parse.parse(html, F1_URL)

    def test_file_upload_is_a_blocker(self):
        self.assertEqual(len(self.spec.blockers), 1)
        self.assertEqual(self.spec.blockers[0].type, parse.TYPE_FILE_UPLOAD)


class TestParseFailures(unittest.TestCase):
    def test_missing_load_data_raises(self):
        with self.assertRaises(parse.NotParseable):
            parse.parse(b"<html>form is closed</html>", F1_URL)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 3: Run the test to verify it fails**

```bash
python3 -m unittest tests.test_parse -v
```

Expected: `ModuleNotFoundError: No module named 'fastform.parse'`

- [ ] **Step 4: Write the implementation**

Create `fastform/parse.py`:

```python
"""Turn a Google Form page into a FormSpec.

Everything comes out of the FB_PUBLIC_LOAD_DATA_ blob embedded in the page.
A closed form does not include that blob, which is why NotParseable exists and
why the caller has to treat it as a distinct state rather than an error.
"""

import html as html_mod
import json
import re
from dataclasses import dataclass, field

TYPE_SHORT_ANSWER = 0
TYPE_PARAGRAPH = 1
TYPE_MULTIPLE_CHOICE = 2
TYPE_DROPDOWN = 3
TYPE_CHECKBOXES = 4
TYPE_LINEAR_SCALE = 5
TYPE_GRID = 7
TYPE_SECTION = 8
TYPE_DATE = 9
TYPE_TIME = 10
TYPE_FILE_UPLOAD = 13

#: Types the direct-POST path cannot satisfy. Hitting one means browser handoff.
BLOCKER_TYPES = frozenset({TYPE_FILE_UPLOAD, TYPE_GRID})

#: Types whose value must match one of the offered options.
CHOICE_TYPES = frozenset({TYPE_MULTIPLE_CHOICE, TYPE_DROPDOWN, TYPE_CHECKBOXES})

_LOAD_DATA_RE = re.compile(
    rb"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.*?\]);\s*</script>", re.S
)
_FORM_ID_RE = re.compile(r"/forms/d/e/([^/]+)/")
_HIDDEN_RE = re.compile(
    rb'<input[^>]+type="hidden"[^>]+name="([^"]+)"[^>]+value="([^"]*)"'
)
#: Present only when the viewer is signed out of a sign-in-required form.
_SIGN_IN_RE = re.compile(rb'data-sign-in-to-continue="true"')
_VIEWER_EMAIL_RE = re.compile(rb'data-user-email-address="([^"]*)"')


class NotParseable(Exception):
    """The page carries no form structure — closed, deleted, or not a form."""


@dataclass
class Question:
    entry_id: str
    text: str
    type: int
    required: bool
    options: list[str] = field(default_factory=list)


@dataclass
class FormSpec:
    form_id: str
    action_path: str
    page_count: int
    questions: list[Question]
    #: Hidden inputs from the page, already HTML-unescaped. Carries `token` and
    #: `tag`, both of which the POST is rejected without, and both of which
    #: change on every page load.
    hidden: dict[str, str] = field(default_factory=dict)

    @property
    def page_history(self) -> str:
        """The pageHistory value that satisfies every section in one POST."""
        return ",".join(str(i) for i in range(self.page_count))

    @property
    def blockers(self) -> list[Question]:
        return [q for q in self.questions if q.type in BLOCKER_TYPES]


def form_id_from_url(url: str) -> str:
    match = _FORM_ID_RE.search(url)
    if not match:
        raise ValueError(f"not a published Google Form URL: {url}")
    return match.group(1)


def extract_load_data(html: bytes) -> list:
    match = _LOAD_DATA_RE.search(html)
    if not match:
        raise NotParseable("FB_PUBLIC_LOAD_DATA_ not found")
    return json.loads(match.group(1))


def requires_sign_in(html: bytes) -> bool:
    """True when this page is a sign-in-required form viewed while signed out.

    Google Forms does not redirect in this case — it serves HTTP 200 with the
    whole question structure present and the inputs disabled. Parsing therefore
    succeeds on a signed-out page, so this check is the only thing standing
    between a dead cookie and a wasted POST.
    """
    return bool(_SIGN_IN_RE.search(html))


def signed_in_email(html: bytes) -> str | None:
    """The viewing account's address, or None when signed out.

    This is an HTML attribute Google populates from the session, so it is a far
    stronger signal than pattern-matching the body for anything email-shaped.
    """
    match = _VIEWER_EMAIL_RE.search(html)
    if not match:
        return None
    value = match.group(1).decode("utf-8", "replace")
    return value or None


def hidden_inputs(html: bytes) -> dict[str, str]:
    """Every hidden form input, HTML-unescaped.

    Unescaping is not optional: `partialResponse` holds JSON whose quotes arrive
    as `&quot;`, and re-encoding the escaped form gets the POST rejected with a
    400 even when every field name is correct.
    """
    return {
        name.decode(): html_mod.unescape(value.decode())
        for name, value in _HIDDEN_RE.findall(html)
    }


def _items(load_data: list) -> list:
    try:
        return load_data[1][1] or []
    except (IndexError, TypeError) as exc:
        raise NotParseable(f"unexpected load data shape: {exc}") from exc


def _options(raw_options) -> list[str]:
    out = []
    for opt in raw_options or []:
        if opt and opt[0]:
            out.append(str(opt[0]))
    return out


def parse(html: bytes, url: str) -> FormSpec:
    load_data = extract_load_data(html)
    form_id = form_id_from_url(url)

    questions: list[Question] = []
    page_count = 1

    for item in _items(load_data):
        item_type = item[3]
        if item_type == TYPE_SECTION:
            page_count += 1
            continue

        title = item[1] or ""
        for entry in item[4] or []:
            questions.append(
                Question(
                    entry_id=str(entry[0]),
                    text=title,
                    type=item_type,
                    required=bool(entry[2]),
                    options=_options(entry[1]),
                )
            )

    return FormSpec(
        form_id=form_id,
        action_path=f"/forms/d/e/{form_id}/formResponse",
        page_count=page_count,
        questions=questions,
        hidden=hidden_inputs(html),
    )
```

- [ ] **Step 5: Run the test to verify it passes**

```bash
python3 -m unittest tests.test_parse -v
```

Expected: `OK`.

If index assumptions were wrong you will see failures naming exactly what broke — a question count of 0 means `item[3]`/`item[4]` are misplaced; garbled `text` means `item[1]` is not the title. Adjust the constants in `parse()` and re-run.

- [ ] **Step 6: Commit**

```bash
git add fastform/parse.py tests/test_parse.py
git commit -m "Add form structure parser"
```

---

### Task 6: Match answers to questions

**Files:**
- Create: `fastform/match.py`
- Create: `tests/test_match.py`

**Interfaces:**
- Consumes: `Question`, `FormSpec`, `BLOCKER_TYPES`, `CHOICE_TYPES` from `fastform.parse`.
- Produces:
  - `FilledForm` dataclass: `pairs: list[tuple[str, str]]`, `gaps: list[Question]`, `blockers: list[Question]`, `confidence: float`
  - `load_bank(path: Path | None = None) -> list[dict]`
  - `normalize(text: str) -> str`
  - `score_question(question, entry) -> float`
  - `fill(spec: FormSpec, bank: list[dict]) -> FilledForm`

- [ ] **Step 1: Write the failing test**

Create `tests/test_match.py`:

```python
import unittest

from fastform import match
from fastform.parse import (
    TYPE_FILE_UPLOAD,
    TYPE_MULTIPLE_CHOICE,
    TYPE_SHORT_ANSWER,
    FormSpec,
    Question,
)


def spec(*questions):
    return FormSpec(
        form_id="X", action_path="/p", page_count=1, questions=list(questions)
    )


BANK = [
    {"match": ["full name", "your name"], "value": "Test Person"},
    {"match": ["email address"], "regex": "e-?mail", "value": "test@example.com"},
    {"match": ["which city"], "value": "Bangkok"},
]


class TestNormalize(unittest.TestCase):
    def test_casefolds_and_strips_punctuation(self):
        self.assertEqual(match.normalize("What is your Name?"), "what is your name")

    def test_collapses_whitespace(self):
        self.assertEqual(match.normalize("a   b\n c"), "a b c")


class TestFill(unittest.TestCase):
    def test_exact_text_match_fills(self):
        s = spec(Question("111", "full name", TYPE_SHORT_ANSWER, True))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [("111", "Test Person")])
        self.assertEqual(filled.gaps, [])

    def test_regex_wins_and_scores_one(self):
        s = spec(Question("222", "Your E-Mail", TYPE_SHORT_ANSWER, True))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [("222", "test@example.com")])
        self.assertEqual(filled.confidence, 1.0)

    def test_unmatched_required_becomes_a_gap(self):
        s = spec(Question("333", "Favourite dinosaur", TYPE_SHORT_ANSWER, True))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [])
        self.assertEqual([q.entry_id for q in filled.gaps], ["333"])

    def test_unmatched_optional_is_omitted_not_a_gap(self):
        s = spec(Question("444", "Favourite dinosaur", TYPE_SHORT_ANSWER, False))
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [])
        self.assertEqual(filled.gaps, [])

    def test_choice_value_must_exist_in_options(self):
        s = spec(
            Question(
                "555",
                "Which city?",
                TYPE_MULTIPLE_CHOICE,
                True,
                options=["Bangkok Metropolitan Region", "Phuket"],
            )
        )
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [])
        self.assertEqual([q.entry_id for q in filled.gaps], ["555"])

    def test_choice_value_present_in_options_fills(self):
        s = spec(
            Question(
                "666",
                "Which city?",
                TYPE_MULTIPLE_CHOICE,
                True,
                options=["Bangkok", "Phuket"],
            )
        )
        filled = match.fill(s, BANK)
        self.assertEqual(filled.pairs, [("666", "Bangkok")])

    def test_blockers_are_reported_separately(self):
        s = spec(Question("777", "Upload", TYPE_FILE_UPLOAD, False))
        filled = match.fill(s, BANK)
        self.assertEqual([q.entry_id for q in filled.blockers], ["777"])

    def test_confidence_is_min_over_required_questions(self):
        s = spec(
            Question("111", "full name", TYPE_SHORT_ANSWER, True),
            Question("333", "Favourite dinosaur", TYPE_SHORT_ANSWER, True),
        )
        filled = match.fill(s, BANK)
        self.assertEqual(filled.confidence, 0.0)

    def test_confidence_is_one_when_no_required_questions(self):
        s = spec(Question("444", "Anything", TYPE_SHORT_ANSWER, False))
        self.assertEqual(match.fill(s, BANK).confidence, 1.0)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
python3 -m unittest tests.test_match -v
```

Expected: `ModuleNotFoundError: No module named 'fastform.match'`

- [ ] **Step 3: Write the implementation**

Create `fastform/match.py`:

```python
"""Match prepared answers to a form's questions by text, never by position.

Position matching breaks the moment a question is added or reordered. Text
matching degrades gracefully: a near miss still scores, and the score is what
decides whether firing is safe or the operator has to look.
"""

import difflib
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from fastform.parse import BLOCKER_TYPES, CHOICE_TYPES, FormSpec, Question

DEFAULT_BANK_PATH = Path(__file__).resolve().parent.parent / "config" / "answers.toml"

#: Below this, a fuzzy hit is treated as no match at all.
FUZZY_FLOOR = 0.6

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)


@dataclass
class FilledForm:
    pairs: list[tuple[str, str]] = field(default_factory=list)
    gaps: list[Question] = field(default_factory=list)
    blockers: list[Question] = field(default_factory=list)
    confidence: float = 1.0


def load_bank(path: Path | None = None) -> list[dict]:
    path = path or DEFAULT_BANK_PATH
    with path.open("rb") as fh:
        return tomllib.load(fh).get("answer", [])


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


def score_question(question: Question, entry: dict) -> float:
    """How well does this bank entry match this question? 0.0 means no match."""
    pattern = entry.get("regex")
    if pattern and re.search(pattern, question.text, re.IGNORECASE):
        return 1.0

    target = normalize(question.text)
    target_tokens = set(target.split())
    best = 0.0

    for phrase in entry.get("match", []):
        candidate = normalize(phrase)
        if not candidate:
            continue
        if candidate == target:
            best = max(best, 0.95)
            continue
        if set(candidate.split()) <= target_tokens:
            best = max(best, 0.8)
            continue
        ratio = difflib.SequenceMatcher(None, candidate, target).ratio()
        if ratio >= FUZZY_FLOOR:
            best = max(best, ratio)

    return best


def _resolve_choice(value: str, options: list[str]) -> str | None:
    """A choice answer must be one of the offered options, or it will be rejected."""
    if not options:
        return value
    normalized = {normalize(o): o for o in options}
    return normalized.get(normalize(value))


def fill(spec: FormSpec, bank: list[dict]) -> FilledForm:
    filled = FilledForm()
    scores: list[float] = []

    for question in spec.questions:
        if question.type in BLOCKER_TYPES:
            filled.blockers.append(question)
            continue

        best_score, best_value = 0.0, None
        for entry in bank:
            score = score_question(question, entry)
            if score > best_score:
                best_score, best_value = score, entry["value"]

        if best_value is not None and question.type in CHOICE_TYPES:
            best_value = _resolve_choice(best_value, question.options)
            if best_value is None:
                best_score = 0.0

        if best_value is not None and best_score > 0.0:
            filled.pairs.append((question.entry_id, best_value))
            if question.required:
                scores.append(best_score)
        elif question.required:
            filled.gaps.append(question)
            scores.append(0.0)

    filled.confidence = min(scores) if scores else 1.0
    return filled
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
python3 -m unittest tests.test_match -v
```

Expected: `Ran 12 tests` … `OK`

- [ ] **Step 5: Commit**

```bash
git add fastform/match.py tests/test_match.py
git commit -m "Add text-based answer matching with confidence scoring"
```

---

### Task 7: Compile the request

**Files:**
- Create: `fastform/compile.py`
- Create: `tests/test_compile.py`

**Interfaces:**
- Consumes: `FormSpec` from `fastform.parse`, `FilledForm` from `fastform.match`, `USER_AGENT` from `fastform.cookies`.
- Produces:
  - `RequestBlob` dataclass: `host: str`, `path: str`, `body: str`, `headers: dict[str, str]`
  - `new_fbzx() -> str`
  - `build(spec, filled, cookie, email=None, fbzx=None) -> RequestBlob`
  - `MissingToken` exception

**Established empirically during the E1 gate — the payload the plan originally specified returns HTTP 400.** Measured against F1 by dropping one field at a time:

| Field | Verdict | Source |
|---|---|---|
| `token` | **Required.** Without it: 400 | `spec.hidden["token"]`, rotates per page load |
| `tag` | **Required.** Without it: 400 | `spec.hidden["tag"]` |
| `emailAddress` | **Required** when the form collects the responder's email | caller supplies; `parse.signed_in_email()` reads it from the page |
| `partialResponse`, `dlut`, `hud` | Optional — dropping them still records | — |

`token` is **not** a reCAPTCHA value: the page carries no recaptcha, grecaptcha, or botguard reference. It is a plain hidden input, which is why scraping it works and why the design survives.

- [ ] **Step 1: Write the failing test**

Create `tests/test_compile.py`:

```python
import unittest
import urllib.parse

from fastform import compile as compile_mod
from fastform.match import FilledForm
from fastform.parse import FormSpec


def spec(pages=1, hidden=None):
    return FormSpec(
        form_id="ABC", action_path="/forms/d/e/ABC/formResponse",
        page_count=pages, questions=[],
        hidden=hidden if hidden is not None else {"token": "TOK", "tag": "TAG"},
    )


class TestNewFbzx(unittest.TestCase):
    def test_is_a_signed_integer_string(self):
        value = compile_mod.new_fbzx()
        int(value)

    def test_differs_between_calls(self):
        self.assertNotEqual(compile_mod.new_fbzx(), compile_mod.new_fbzx())


class TestBuild(unittest.TestCase):
    def _fields(self, blob):
        return dict(urllib.parse.parse_qsl(blob.body))

    def test_entry_pairs_are_prefixed(self):
        filled = FilledForm(pairs=[("123", "Alice")])
        blob = compile_mod.build(spec(), filled, "SID=x", fbzx="-1")
        self.assertEqual(self._fields(blob)["entry.123"], "Alice")

    def test_includes_fvv_and_timestamp(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        fields = self._fields(blob)
        self.assertEqual(fields["fvv"], "1")
        self.assertEqual(fields["submissionTimestamp"], "-1")

    def test_page_history_covers_every_section(self):
        blob = compile_mod.build(spec(pages=3), FilledForm(), "SID=x", fbzx="-1")
        self.assertEqual(self._fields(blob)["pageHistory"], "0,1,2")

    def test_cookie_and_content_type_headers(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=abc", fbzx="-1")
        self.assertEqual(blob.headers["Cookie"], "SID=abc")
        self.assertEqual(
            blob.headers["Content-Type"], "application/x-www-form-urlencoded"
        )

    def test_referer_points_at_the_viewform(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        self.assertEqual(
            blob.headers["Referer"],
            "https://docs.google.com/forms/d/e/ABC/viewform",
        )

    def test_unicode_values_survive_encoding(self):
        filled = FilledForm(pairs=[("1", "กรุงเทพ")])
        blob = compile_mod.build(spec(), filled, "SID=x", fbzx="-1")
        self.assertEqual(self._fields(blob)["entry.1"], "กรุงเทพ")

    def test_generates_fbzx_when_not_supplied(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x")
        int(self._fields(blob)["fbzx"])

    def test_content_length_matches_encoded_body(self):
        filled = FilledForm(pairs=[("1", "กรุงเทพ")])
        blob = compile_mod.build(spec(), filled, "SID=x", fbzx="-1")
        self.assertEqual(
            blob.headers["Content-Length"],
            str(len(blob.body.encode("utf-8"))),
        )

    def test_carries_token_and_tag_from_the_page(self):
        # Measured: dropping either gets the POST rejected with 400.
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        fields = self._fields(blob)
        self.assertEqual(fields["token"], "TOK")
        self.assertEqual(fields["tag"], "TAG")

    def test_missing_token_raises_rather_than_posting_garbage(self):
        with self.assertRaises(compile_mod.MissingToken):
            compile_mod.build(
                spec(hidden={"tag": "TAG"}), FilledForm(), "SID=x", fbzx="-1"
            )

    def test_missing_tag_raises(self):
        with self.assertRaises(compile_mod.MissingToken):
            compile_mod.build(
                spec(hidden={"token": "TOK"}), FilledForm(), "SID=x", fbzx="-1"
            )

    def test_email_included_when_supplied(self):
        blob = compile_mod.build(
            spec(), FilledForm(), "SID=x", email="a@b.test", fbzx="-1"
        )
        self.assertEqual(self._fields(blob)["emailAddress"], "a@b.test")

    def test_email_omitted_when_not_supplied(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        self.assertNotIn("emailAddress", self._fields(blob))

    def test_page_fbzx_preferred_over_generated(self):
        s = spec(hidden={"token": "TOK", "tag": "TAG", "fbzx": "42"})
        blob = compile_mod.build(s, FilledForm(), "SID=x")
        self.assertEqual(self._fields(blob)["fbzx"], "42")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
python3 -m unittest tests.test_compile -v
```

Expected: `ModuleNotFoundError: No module named 'fastform.compile'`

- [ ] **Step 3: Write the implementation**

Create `fastform/compile.py`:

```python
"""Turn a filled form into a ready-to-send request.

Everything expensive happens here, at arm time. Sending is then a socket write
with nothing left to compute — which is the whole point of separating this from
transport.
"""

import random
import urllib.parse
from dataclasses import dataclass

from fastform.cookies import USER_AGENT
from fastform.match import FilledForm
from fastform.parse import FormSpec

HOST = "docs.google.com"

#: Hidden inputs the server rejects the POST without. Established by dropping
#: each field in turn against a real form: omitting either yields HTTP 400.
REQUIRED_HIDDEN = ("token", "tag")


class MissingToken(Exception):
    """The page did not yield `token`/`tag`, so no POST can succeed.

    Raised rather than sending a request that is certain to 400 — the failure is
    better surfaced at arm time than as a mystery rejection mid-run.
    """


@dataclass
class RequestBlob:
    host: str
    path: str
    body: str
    headers: dict[str, str]


def new_fbzx() -> str:
    """A fresh anti-duplicate token, in the same shape Google's own pages emit."""
    return str(random.randint(-(2**63), 2**63 - 1))


def build(
    spec: FormSpec,
    filled: FilledForm,
    cookie: str,
    email: str | None = None,
    fbzx: str | None = None,
) -> RequestBlob:
    missing = [k for k in REQUIRED_HIDDEN if not spec.hidden.get(k)]
    if missing:
        raise MissingToken(
            f"page yielded no {', '.join(missing)} — the POST would be rejected"
        )

    fields: list[tuple[str, str]] = [
        (f"entry.{entry_id}", value) for entry_id, value in filled.pairs
    ]
    if email:
        fields.append(("emailAddress", email))
    fields.append(("fvv", "1"))
    # Prefer the page's own fbzx; it is already paired with this token.
    fields.append(("fbzx", fbzx or spec.hidden.get("fbzx") or new_fbzx()))
    fields.append(("pageHistory", spec.page_history))
    for key in REQUIRED_HIDDEN:
        fields.append((key, spec.hidden[key]))
    fields.append(("submissionTimestamp", "-1"))

    body = urllib.parse.urlencode(fields, encoding="utf-8")
    viewform = f"https://{HOST}/forms/d/e/{spec.form_id}/viewform"

    return RequestBlob(
        host=HOST,
        path=spec.action_path,
        body=body,
        headers={
            "Cookie": cookie,
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": str(len(body.encode("utf-8"))),
            "Referer": viewform,
            "Origin": f"https://{HOST}",
        },
    )
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
python3 -m unittest tests.test_compile -v
```

Expected: `Ran 10 tests` … `OK`

- [ ] **Step 5: Commit**

```bash
git add fastform/compile.py tests/test_compile.py
git commit -m "Add request compiler"
```

---

### Task 8: Dry-run tool and the cURL diff

**Files:**
- Create: `tools/dryrun.py`
- Create: `tools/curl_diff.py`

**Interfaces:**
- Consumes: `cookies`, `parse`, `match`, `compile` from Tasks 2, 5, 6, 7.
- Produces: `tools/dryrun.py --url <URL>` printing the request that would be sent. No later task imports these.

This is the highest-value verification in the plan: it catches every missing field at once by comparing against a request Google actually accepted.

- [ ] **Step 1: Write the dry-run tool**

Create `tools/dryrun.py`:

```python
"""Build the request for a form and print it. Sends nothing.

Usage:
    python3 tools/dryrun.py --url <viewform-url>
"""

import argparse
import http.client
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse  # noqa: E402


def fetch(url: str, cookie: str) -> bytes:
    parts = urllib.parse.urlsplit(url)
    conn = http.client.HTTPSConnection(parts.netloc, timeout=15)
    try:
        conn.request(
            "GET",
            parts.path + ("?" + parts.query if parts.query else ""),
            headers={"Cookie": cookie, "User-Agent": cookies.USER_AGENT},
        )
        resp = conn.getresponse()
        return resp.read()
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    args = ap.parse_args()

    cookie = cookies.load()
    html = fetch(args.url, cookie)

    try:
        spec = parse.parse(html, args.url)
    except parse.NotParseable as exc:
        print(f"NOT PARSEABLE: {exc}")
        print("The form is closed, deleted, or the cookie is not signed in.")
        return 2

    filled = match.fill(spec, match.load_bank())
    blob = compile_mod.build(spec, filled, cookie)

    print(f"form_id      {spec.form_id}")
    print(f"pages        {spec.page_count}  (pageHistory={spec.page_history})")
    print(f"questions    {len(spec.questions)}")
    print(f"confidence   {filled.confidence:.2f}")
    print()

    for question in spec.questions:
        value = dict(filled.pairs).get(question.entry_id)
        flag = "REQ" if question.required else "opt"
        status = value if value is not None else "— unfilled —"
        print(f"  [{flag}] entry.{question.entry_id:<12} {question.text[:44]:<46} {status}")

    if filled.gaps:
        print(f"\nGAPS ({len(filled.gaps)}) — required and unmatched:")
        for question in filled.gaps:
            print(f"  entry.{question.entry_id}  {question.text}")

    if filled.blockers:
        print(f"\nBLOCKERS ({len(filled.blockers)}) — direct POST cannot satisfy these:")
        for question in filled.blockers:
            print(f"  entry.{question.entry_id}  type={question.type}  {question.text}")

    print(f"\nPOST https://{blob.host}{blob.path}")
    for key, value in blob.headers.items():
        shown = "<redacted>" if key == "Cookie" else value
        print(f"  {key}: {shown}")
    print(f"\nbody: {blob.body}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Run it against F1**

```bash
cd /Users/supa/projects/active/fastform
python3 tools/dryrun.py --url '<F1_VIEWFORM_URL>'
```

Expected: three questions listed, all filled, `confidence 0.80` or higher, no gaps, no blockers, and a body containing three `entry.*` fields plus `fvv`, `fbzx`, `pageHistory`, `submissionTimestamp`.

- [ ] **Step 3: Run it against F4 to confirm blocker detection**

```bash
python3 tools/dryrun.py --url '<F4_VIEWFORM_URL>'
```

Expected: a `BLOCKERS (1)` section naming the file upload question with `type=13`.

- [ ] **Step 4: Write the cURL diff tool**

Create `tools/curl_diff.py`:

```python
"""Compare our generated POST body against a real one captured from DevTools.

Any field Google's own page sent that we do not is a candidate explanation for
a rejected submission.

Usage:
    python3 tools/curl_diff.py --curl fixtures/f1-manual-submit.curl.txt --url <viewform-url>
"""

import argparse
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse  # noqa: E402
from tools.dryrun import fetch  # noqa: E402

_DATA_RE = re.compile(r"--data(?:-raw|-urlencode)?\s+\$?'(.*?)'", re.S)


def curl_fields(text: str) -> dict[str, str]:
    chunks = _DATA_RE.findall(text)
    if not chunks:
        raise SystemExit("no --data section found in the cURL file")
    return dict(urllib.parse.parse_qsl("&".join(chunks), keep_blank_values=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--curl", required=True)
    ap.add_argument("--url", required=True)
    args = ap.parse_args()

    theirs = curl_fields(Path(args.curl).read_text(encoding="utf-8"))

    cookie = cookies.load()
    spec = parse.parse(fetch(args.url, cookie), args.url)
    filled = match.fill(spec, match.load_bank())
    ours = dict(
        urllib.parse.parse_qsl(
            compile_mod.build(spec, filled, cookie).body, keep_blank_values=True
        )
    )

    missing = sorted(set(theirs) - set(ours))
    extra = sorted(set(ours) - set(theirs))

    print(f"chrome sent {len(theirs)} fields, we send {len(ours)}\n")

    if missing:
        print("MISSING — Chrome sent these and we do not:")
        for key in missing:
            print(f"  {key} = {theirs[key]!r}")
    else:
        print("MISSING — none")

    print()
    if extra:
        print("EXTRA — we send these and Chrome did not:")
        for key in extra:
            print(f"  {key} = {ours[key]!r}")
    else:
        print("EXTRA — none")

    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 5: Run the diff**

```bash
touch tools/__init__.py
python3 tools/curl_diff.py --curl fixtures/f1-manual-submit.curl.txt --url '<F1_VIEWFORM_URL>'
```

Expected: `MISSING — none`.

If fields are listed as missing, add them to `fastform/compile.py`'s `fields` list, add a test in `tests/test_compile.py` asserting each new field is present, and re-run until the diff is clean. Common additions are `entry.<id>_sentinel` fields for checkbox questions and a `draftResponse` parameter.

- [ ] **Step 6: Commit**

```bash
git add tools/dryrun.py tools/curl_diff.py tools/__init__.py
git commit -m "Add dry-run and cURL diff verification tools"
```

---

### Task 9: Classify responses

**Files:**
- Create: `fastform/classify.py`
- Create: `tests/test_classify.py`
- Create: `tools/capture_responses.py`

**Interfaces:**
- Consumes: `cookies`, `parse`, `match`, `compile` from earlier tasks.
- Produces:
  - `Outcome` enum: `RECORDED`, `REJECTED`, `CLOSED`, `ALREADY_RESPONDED`, `AUTH_FAIL`, `UNKNOWN`
  - `classify(status: int, location: str | None, body: bytes) -> Outcome`

The fixtures are the specification here. Capture them first, look at them, then make the classifier satisfy them.

- [ ] **Step 1: Write the capture tool**

Create `tools/capture_responses.py`:

```python
"""Capture real response bodies for each outcome, to use as classifier fixtures.

Usage:
    python3 tools/capture_responses.py --url <viewform-url> --name success
"""

import argparse
import http.client
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse  # noqa: E402
from tools.dryrun import fetch  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--name", required=True, help="fixture suffix, e.g. success")
    ap.add_argument(
        "--drop-one-required",
        action="store_true",
        help="omit a single required field, to provoke a validation rejection",
    )
    args = ap.parse_args()

    cookie = cookies.load()
    html = fetch(args.url, cookie)

    try:
        spec = parse.parse(html, args.url)
    except parse.NotParseable:
        FIXTURES.joinpath(f"resp-{args.name}.bin").write_bytes(html)
        print(f"form not parseable; saved the GET body as resp-{args.name}.bin")
        return 0

    filled = match.fill(spec, match.load_bank())

    if args.drop_one_required:
        # Drop exactly one required answer rather than emptying the payload.
        # An entirely empty POST risks being treated as a draft rather than a
        # rejection, which would make the fixture the wrong shape.
        required_ids = {q.entry_id for q in spec.questions if q.required}
        for index, (entry_id, _) in enumerate(filled.pairs):
            if entry_id in required_ids:
                dropped = filled.pairs.pop(index)
                print(f"dropped required field entry.{dropped[0]}")
                break
        else:
            raise SystemExit("no required field was filled — nothing to drop")

    blob = compile_mod.build(spec, filled, cookie)
    conn = http.client.HTTPSConnection(blob.host, timeout=15)
    try:
        conn.request("POST", blob.path, body=blob.body, headers=blob.headers)
        resp = conn.getresponse()
        body = resp.read()
    finally:
        conn.close()

    out = FIXTURES / f"resp-{args.name}.bin"
    out.write_bytes(body)
    print(f"status={resp.status} location={resp.getheader('Location')} bytes={len(body)}")
    print(f"saved {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Capture all five fixtures**

All four go against F1, in this order. Two of them need a Forms setting toggled
first — do them in sequence, not out of order.

```bash
cd /Users/supa/projects/active/fastform

# 1. success — F1 has limit-to-1 off, so this is repeatable
python3 tools/capture_responses.py --url '<F1_VIEWFORM_URL>' --name success

# 2. rejected — one required field omitted
python3 tools/capture_responses.py --url '<F1_VIEWFORM_URL>' --name rejected --drop-one-required
```

**3. closed.** In the Forms UI, turn **OFF** F1's "Accepting responses". Then:

```bash
python3 tools/capture_responses.py --url '<F1_VIEWFORM_URL>' --name closed
```

The tool takes its not-parseable branch here and saves the GET body — that page
*is* the closed-form page, which is what the classifier needs. Now turn
**Accepting responses back ON.**

**4. already-responded.** In the Forms UI, turn **ON** F1's "Limit to 1 response".
The rows already in the sheet make your account count as having responded. Then:

```bash
python3 tools/capture_responses.py --url '<F1_VIEWFORM_URL>' --name already
```

This also takes the not-parseable branch, because an already-responded form does
not render its questions. Now turn **Limit to 1 response back OFF**, or Task 11's
end-to-end check will fail.

There is deliberately no `authfail` fixture. `AUTH_FAIL` is detected from the
redirect status and `Location` header, neither of which a saved body preserves —
the fixture would be unusable, and the structural unit test in Step 4 already
covers it. Capturing it would also mean temporarily overwriting your real
`config/cookies.txt`, which is a needless risk for an artifact nothing reads.

Verify all four exist:

```bash
ls -la fixtures/resp-*.bin
```

Expected: `resp-success.bin`, `resp-rejected.bin`, `resp-closed.bin`, `resp-already.bin` (plus `resp-e1.bin` from Task 3).

- [ ] **Step 3: Inspect what actually distinguishes them**

```bash
for f in fixtures/resp-*.bin; do
  echo "=== $f  ($(wc -c < "$f") bytes)"
  echo -n "  FB_PUBLIC_LOAD_DATA_: "; grep -c FB_PUBLIC_LOAD_DATA_ "$f" || true
  echo -n "  freebirdFormviewerViewResponseConfirm: "; grep -c freebirdFormviewerViewResponseConfirm "$f" || true
done
```

Read the output. Note which markers are present in which fixture — the implementation in Step 5 uses these, and **your values may differ from the ones written there.** Adjust the constants to match what you observe.

- [ ] **Step 4: Write the failing test**

Create `tests/test_classify.py`:

```python
import unittest
from pathlib import Path

from fastform.classify import Outcome, classify

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class TestClassifyRealFixtures(unittest.TestCase):
    """Ground truth: bodies captured from real submissions to F1.

    resp-success.bin is the case an earlier classifier got wrong (reported
    REJECTED on a recorded submission), so it is the most important row here.
    """

    def test_success_is_recorded(self):
        body = (FIXTURES / "resp-success.bin").read_bytes()
        self.assertEqual(classify(200, None, body), Outcome.RECORDED)

    def test_rejected_is_rejected(self):
        body = (FIXTURES / "resp-rejected.bin").read_bytes()
        self.assertEqual(classify(400, None, body), Outcome.REJECTED)

    def test_closed_landing_page_is_closed(self):
        body = (FIXTURES / "resp-closed.bin").read_bytes()
        self.assertEqual(classify(200, None, body), Outcome.CLOSED)


class TestClassifyRedirects(unittest.TestCase):
    def test_302_to_closedform_is_closed(self):
        self.assertEqual(
            classify(302, "https://docs.google.com/forms/u/0/d/e/X/closedform", b""),
            Outcome.CLOSED,
        )

    def test_302_to_accounts_is_auth_fail(self):
        self.assertEqual(
            classify(302, "https://accounts.google.com/ServiceLogin", b""),
            Outcome.AUTH_FAIL,
        )

    def test_other_redirect_is_unknown(self):
        self.assertEqual(
            classify(302, "https://docs.google.com/forms/d/e/X/viewform", b""),
            Outcome.UNKNOWN,
        )


class TestClassifyStructural(unittest.TestCase):
    def test_signed_out_200_is_auth_fail_not_rejected(self):
        # A signed-out sign-in-required form is served as 200 with the whole
        # form. Without the sign-in check this reaches the form-element branch
        # and reports REJECTED, sending the operator after a phantom payload bug.
        body = (
            b'<div data-sign-in-to-continue="true"></div>'
            b"<script>var FB_PUBLIC_LOAD_DATA_ = [];</script>"
            b'<form action="https://docs.google.com/forms/d/e/X/formResponse">'
        )
        self.assertEqual(classify(200, None, body), Outcome.AUTH_FAIL)

    def test_form_element_on_200_is_rejected(self):
        body = b'<form action="https://docs.google.com/forms/d/e/X/formResponse">'
        self.assertEqual(classify(200, None, body), Outcome.REJECTED)

    def test_terminal_page_without_markers_is_unknown(self):
        # No form, but no recorded marker either: never guess RECORDED.
        self.assertEqual(classify(200, None, b"<html>something else</html>"), Outcome.UNKNOWN)

    def test_server_error_is_unknown(self):
        self.assertEqual(classify(500, None, b"oops"), Outcome.UNKNOWN)

    def test_empty_body_is_unknown(self):
        self.assertEqual(classify(200, None, b""), Outcome.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 5: Write the implementation**

Create `fastform/classify.py`:

```python
"""Decide what a response means, from measured fixtures — not guesses.

Every rule here was derived from real captured responses (see fixtures/README).
The signals are structural and locale-independent, which matters because the
account under test renders Forms in Thai. An earlier version keyed on
`FB_PUBLIC_LOAD_DATA_` reappearing and on `freebird*` CSS classes; both were
wrong — the success page also carries `FB_PUBLIC_LOAD_DATA_`, and those classes
do not exist in current markup. That mistake reported a recorded submission as
REJECTED, which is the worst error available because it invites a retry.
"""

from enum import Enum
from urllib.parse import urlsplit

#: The actual <form ...> element. Present only when the form came back for
#: another attempt, i.e. the submission did NOT record. This is the primary
#: recorded-vs-rejected discriminator.
FORM_ELEMENT = b"<form action"

#: Present on a live/rejected form AND on the success confirmation page, so it
#: proves nothing on its own. Used only to tell the closed page (which lacks it)
#: apart from a followed-through confirmation.
LOAD_DATA = b"FB_PUBLIC_LOAD_DATA_"

#: Present only when a sign-in-required form is viewed signed out. Google serves
#: that as HTTP 200 with the full form, never a redirect, so this must be checked
#: before the form-element test or a dead cookie reads as REJECTED.
SIGN_IN_MARKER = b'data-sign-in-to-continue="true"'

#: The closed-form landing page (reached via a 302 to /closedform).
CLOSED_MARKER = b"closedform"

#: Positive confirmation signals. vHW8K is the structural wrapper class; the
#: English phrase is a secondary check that, usefully, renders in English even
#: on a Thai UI. RECORDED requires one of these, never mere absence of a form,
#: so an unrecognised terminal page falls through to UNKNOWN rather than being
#: mistaken for a success.
RECORDED_MARKERS = (b"vHW8K", b"has been recorded")


class Outcome(str, Enum):
    RECORDED = "RECORDED"
    REJECTED = "REJECTED"
    CLOSED = "CLOSED"
    ALREADY_RESPONDED = "ALREADY_RESPONDED"
    AUTH_FAIL = "AUTH_FAIL"
    UNKNOWN = "UNKNOWN"


def _has_any(body: bytes, markers) -> bool:
    return any(marker in body for marker in markers)


def classify(status: int, location: str | None, body: bytes) -> Outcome:
    # Redirects carry the signal before any body is read. A closed form 302s to
    # /closedform; a dead session 302s to accounts.google.com.
    if status in (301, 302, 303, 307, 308):
        loc = location or ""
        if "accounts.google.com" in loc:
            return Outcome.AUTH_FAIL
        if urlsplit(loc).path.endswith("/closedform"):
            return Outcome.CLOSED
        return Outcome.UNKNOWN

    if not body:
        return Outcome.UNKNOWN

    # Signed-out sign-in-required form: HTTP 200 with the whole form present.
    # Must precede the form-element test below.
    if SIGN_IN_MARKER in body:
        return Outcome.AUTH_FAIL

    # The closed landing page, if a redirect was followed through to it.
    if CLOSED_MARKER in body and LOAD_DATA not in body:
        return Outcome.CLOSED

    # A re-rendered form means the submission did not take. Measured rejects come
    # back 400, but keying on the form element as well as the status is stronger.
    if status == 400 or FORM_ELEMENT in body:
        return Outcome.REJECTED

    # Terminal confirmation page: no form element, positive recorded marker.
    if _has_any(body, RECORDED_MARKERS):
        return Outcome.RECORDED

    return Outcome.UNKNOWN
```

- [ ] **Step 6: Run the test**

```bash
python3 -m unittest tests.test_classify -v
```

Expected: `OK`.

If a fixture maps to the wrong outcome, the markers above do not match your account's pages. Go back to Step 3's output, find a string that is present in exactly one fixture, and use it. **Do not weaken the test to match the code** — the fixtures are ground truth.

- [ ] **Step 7: Commit**

```bash
git add fastform/classify.py tests/test_classify.py tools/capture_responses.py fixtures/resp-*.bin
git commit -m "Add response classifier with captured fixtures"
```

---

### Task 10: Warm connection transport

**Files:**
- Create: `fastform/transport.py`
- Create: `tests/test_transport.py`

**Interfaces:**
- Consumes: `USER_AGENT` from `fastform.cookies`, `RequestBlob` from `fastform.compile`.
- Produces:
  - `Response` dataclass: `status: int`, `location: str | None`, `body: bytes`, `elapsed_ms: float`
  - `WarmConnection` class: `connect()`, `heartbeat()`, `get(path, cookie) -> Response`, `send(blob) -> Response`, `close()`

**Be clear about what this buys at Phase 4.** A hand-run tool connects on demand,
so the connection is cold on first use and none of the spec's warm-pool latency
win applies yet — that needs a long-running daemon, which is Phase 7. What this
does buy immediately is real: `fire.py` performs its GET and its POST on the
same connection, so the POST costs no handshake at all. One saved TLS setup on
the request that matters. The pool of 2–3 connections and the heartbeat loop are
Phase 7's job; `heartbeat()` exists here because it is small and belongs with
the class it operates on, not because anything in this plan calls it in a loop.

- [ ] **Step 1: Write the failing test**

Uses a local `http.server`, so no external network.

Create `tests/test_transport.py`:

```python
import http.server
import threading
import unittest

from fastform.compile import RequestBlob
from fastform.transport import Response, WarmConnection


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"echo:" + body)

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class TestWarmConnection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _conn(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
        conn.connect()
        self.addCleanup(conn.close)
        return conn

    def test_send_returns_body_and_status(self):
        conn = self._conn()
        blob = RequestBlob(
            host="127.0.0.1", path="/x", body="a=1",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp = conn.send(blob)
        self.assertIsInstance(resp, Response)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, b"echo:a=1")

    def test_records_elapsed_time(self):
        conn = self._conn()
        blob = RequestBlob(host="127.0.0.1", path="/x", body="a=1", headers={})
        self.assertGreater(conn.send(blob).elapsed_ms, 0.0)

    def test_connection_is_reusable(self):
        conn = self._conn()
        blob = RequestBlob(host="127.0.0.1", path="/x", body="a=1", headers={})
        self.assertEqual(conn.send(blob).status, 200)
        self.assertEqual(conn.send(blob).status, 200)

    def test_heartbeat_keeps_it_alive(self):
        conn = self._conn()
        self.assertTrue(conn.heartbeat("/ping", "SID=x"))

    def test_send_before_connect_raises(self):
        conn = WarmConnection("127.0.0.1", port=self.port, use_tls=False)
        blob = RequestBlob(host="127.0.0.1", path="/x", body="", headers={})
        with self.assertRaises(RuntimeError):
            conn.send(blob)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
python3 -m unittest tests.test_transport -v
```

Expected: `ModuleNotFoundError: No module named 'fastform.transport'`

- [ ] **Step 3: Write the implementation**

Create `fastform/transport.py`:

```python
"""Hold a connection open so sending costs a socket write, not a handshake.

A cold DNS + TCP + TLS setup to docs.google.com on residential internet is
150-350ms and highly variable — bigger and jitterier than anything else in the
path. Connecting early and heartbeating turns that into zero.
"""

import http.client
import time
from dataclasses import dataclass

from fastform.compile import RequestBlob
from fastform.cookies import USER_AGENT


@dataclass
class Response:
    status: int
    location: str | None
    body: bytes
    elapsed_ms: float


class WarmConnection:
    """One pre-established HTTP connection, reused across requests."""

    def __init__(
        self,
        host: str,
        port: int | None = None,
        timeout: float = 15.0,
        use_tls: bool = True,
    ):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.use_tls = use_tls
        self._conn: http.client.HTTPConnection | None = None

    def connect(self) -> None:
        cls = (
            http.client.HTTPSConnection if self.use_tls else http.client.HTTPConnection
        )
        self._conn = cls(self.host, port=self.port, timeout=self.timeout)
        self._conn.connect()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _request(self, method, path, body, headers) -> Response:
        if self._conn is None:
            raise RuntimeError("connect() must be called before sending")
        started = time.perf_counter_ns()
        self._conn.request(method, path, body=body, headers=headers)
        resp = self._conn.getresponse()
        payload = resp.read()  # must drain fully or the connection cannot be reused
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
        return Response(
            status=resp.status,
            location=resp.getheader("Location"),
            body=payload,
            elapsed_ms=elapsed_ms,
        )

    def get(self, path: str, cookie: str) -> Response:
        return self._request(
            "GET", path, None, {"Cookie": cookie, "User-Agent": USER_AGENT}
        )

    def send(self, blob: RequestBlob) -> Response:
        return self._request("POST", blob.path, blob.body, blob.headers)

    def heartbeat(self, path: str, cookie: str) -> bool:
        """Keep the socket and any NAT mapping alive. Reconnects on failure."""
        try:
            self.get(path, cookie)
            return True
        except (OSError, http.client.HTTPException):
            self.close()
            try:
                self.connect()
                return True
            except OSError:
                return False
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
python3 -m unittest tests.test_transport -v
```

Expected: `Ran 5 tests` … `OK`

- [ ] **Step 5: Commit**

```bash
git add fastform/transport.py tests/test_transport.py
git commit -m "Add warm connection transport"
```

---

### Task 11: The single-shot sender

**Files:**
- Create: `fastform/fire.py`
- Create: `tests/test_fire.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: every module from Tasks 2, 5, 6, 7, 9, 10.
- Produces: `python3 -m fastform.fire --url <URL>` — the deliverable for Phases 0–4.

**This sender fires exactly once.** No loop, no resend path. It cannot double-submit because there is no code that sends twice. Retry discipline arrives in spec Phase 6, after calibration measures what is actually safe. Until then a timed-out send is a loss and the operator falls back to the browser.

- [ ] **Step 1: Write the failing test**

Only the pure decision logic is unit-tested; the network path is verified manually in Step 5.

Create `tests/test_fire.py`:

```python
import tempfile
import unittest
from pathlib import Path

from fastform.fire import ExitCode, decide_exit, load_profile
from fastform.classify import Outcome


class TestDecideExit(unittest.TestCase):
    def test_recorded_is_success(self):
        self.assertEqual(decide_exit(Outcome.RECORDED), ExitCode.OK)

    def test_already_responded_is_success(self):
        self.assertEqual(decide_exit(Outcome.ALREADY_RESPONDED), ExitCode.OK)

    def test_rejected_is_payload_error(self):
        self.assertEqual(decide_exit(Outcome.REJECTED), ExitCode.REJECTED)

    def test_closed_is_its_own_code(self):
        self.assertEqual(decide_exit(Outcome.CLOSED), ExitCode.CLOSED)

    def test_auth_fail_is_its_own_code(self):
        self.assertEqual(decide_exit(Outcome.AUTH_FAIL), ExitCode.AUTH)

    def test_unknown_is_undetermined(self):
        self.assertEqual(decide_exit(Outcome.UNKNOWN), ExitCode.UNDETERMINED)

    def test_every_outcome_maps(self):
        # No outcome may fall through decide_exit and KeyError at fire time.
        for outcome in Outcome:
            self.assertIsInstance(decide_exit(outcome), ExitCode)


class TestLoadProfile(unittest.TestCase):
    def _write(self, text):
        p = Path(tempfile.mkdtemp()) / "profile.toml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_reads_the_profile(self):
        p = self._write('[chrome]\nprofile = "Profile 1"\n')
        self.assertEqual(load_profile(p), "Profile 1")

    def test_unset_profile_is_none(self):
        p = self._write("[chrome]\n# profile =\n")
        self.assertIsNone(load_profile(p))

    def test_empty_string_is_none(self):
        p = self._write('[chrome]\nprofile = ""\n')
        self.assertIsNone(load_profile(p))

    def test_missing_chrome_table_is_none(self):
        p = self._write("[other]\nx = 1\n")
        self.assertIsNone(load_profile(p))

    def test_missing_file_is_none(self):
        self.assertIsNone(load_profile(Path(tempfile.mkdtemp()) / "nope.toml"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

```bash
python3 -m unittest tests.test_fire -v
```

Expected: `ModuleNotFoundError: No module named 'fastform.fire'`

- [ ] **Step 3: Write the implementation**

Create `fastform/fire.py`:

```python
"""Fetch a form, fill it, submit it once, and report what happened.

Deliberately single-shot: there is no retry path anywhere in this file. There
is no server-side duplicate protection (measured — no fbzx dedupe, limit-to-one
does not bind a direct POST), so the only safe number of sends is one and the
RECORDED stop is the sole safeguard against a duplicate row. Spec Phase 6
replaces this with measured retry discipline.
"""

import argparse
import subprocess
import sys
import tomllib
import urllib.parse
from enum import IntEnum
from pathlib import Path

from fastform import compile as compile_mod
from fastform import classify as classify_mod
from fastform import cookies, match, parse
from fastform.transport import WarmConnection

PROFILE_CONFIG = Path(__file__).resolve().parent.parent / "config" / "profile.toml"


class ExitCode(IntEnum):
    OK = 0
    REJECTED = 1
    NOT_PARSEABLE = 2
    CLOSED = 3
    AUTH = 4
    UNDETERMINED = 5
    GAPS = 6
    CONFIG = 7


_EXIT_BY_OUTCOME = {
    classify_mod.Outcome.RECORDED: ExitCode.OK,
    classify_mod.Outcome.ALREADY_RESPONDED: ExitCode.OK,
    classify_mod.Outcome.REJECTED: ExitCode.REJECTED,
    classify_mod.Outcome.CLOSED: ExitCode.CLOSED,
    classify_mod.Outcome.AUTH_FAIL: ExitCode.AUTH,
    classify_mod.Outcome.UNKNOWN: ExitCode.UNDETERMINED,
}


def decide_exit(outcome: "classify_mod.Outcome") -> ExitCode:
    return _EXIT_BY_OUTCOME[outcome]


def load_profile(path: Path | None = None) -> str | None:
    """The Chrome profile pinned in config, or None if unset/absent.

    Returning None (not raising) lets main() print the available accounts, which
    is more useful than a bare error when the operator has not chosen yet.
    """
    path = path or PROFILE_CONFIG
    if not path.exists():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    value = data.get("chrome", {}).get("profile")
    return value or None


def open_in_browser(url: str) -> None:
    """Start the browser fallback loading in parallel. Costs nothing if unused."""
    try:
        subprocess.Popen(
            ["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except OSError:
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fastform.fire")
    ap.add_argument("--url", required=True)
    ap.add_argument("--profile", help="Chrome profile name; overrides config/profile.toml")
    ap.add_argument(
        "--no-browser", action="store_true", help="skip opening the fallback tab"
    )
    ap.add_argument(
        "--force", action="store_true", help="submit even if required answers are missing"
    )
    args = ap.parse_args(argv)

    # Resolve the Chrome profile before anything else. Refusing to guess is
    # deliberate: the wrong profile submits as the wrong person.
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

    if not args.no_browser:
        open_in_browser(args.url)

    # Cookies are read live from Chrome, never a saved header — Chrome rotates
    # the session token continuously and a captured header dies within minutes.
    try:
        cookie = cookies.cookie_header_from_chrome(profile)
    except cookies.ChromeCookieError as exc:
        print(f"COOKIE ERROR: {exc}")
        print("Is Chrome signed in on that profile? Use the browser tab.")
        return int(ExitCode.CONFIG)

    parts = urllib.parse.urlsplit(args.url)
    conn = WarmConnection(parts.netloc)
    conn.connect()
    try:
        path = parts.path + ("?" + parts.query if parts.query else "")
        page = conn.get(path, cookie)

        # Auth check BEFORE parsing. A signed-out sign-in-required form still
        # serves the full question structure at HTTP 200, so parsing would
        # succeed and we would only learn the truth from a wasted POST.
        if parse.requires_sign_in(page.body):
            print(f"AUTH FAIL: the form loaded signed out for profile {profile!r}.")
            print("That Chrome profile's Google session is not active. Use the browser tab.")
            return int(ExitCode.AUTH)

        email = parse.signed_in_email(page.body)

        try:
            spec = parse.parse(page.body, args.url)
        except parse.NotParseable as exc:
            print(f"NOT PARSEABLE: {exc}")
            if page.status in (301, 302, 303, 307, 308):
                # A shortened forms.gle link lands here. Redirects are not
                # followed at this phase — say so rather than blaming the form.
                print(f"The URL redirected to: {page.location}")
                print("Pass the full https://docs.google.com/forms/d/e/.../viewform URL.")
            else:
                print("Form is closed, already responded to, or deleted.")
            print("Use the browser tab.")
            return int(ExitCode.NOT_PARSEABLE)

        filled = match.fill(spec, match.load_bank())

        if filled.blockers:
            print(f"BLOCKED: {len(filled.blockers)} question(s) the direct POST cannot fill:")
            for question in filled.blockers:
                print(f"  type={question.type}  {question.text}")
            print("Use the browser tab.")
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
            print("Use the browser tab.")
            return int(ExitCode.NOT_PARSEABLE)

        result = conn.send(blob)
        outcome = classify_mod.classify(result.status, result.location, result.body)

        print(f"outcome    {outcome.value}")
        print(f"status     {result.status}")
        print(f"elapsed    {result.elapsed_ms:.1f} ms")
        print(f"confidence {filled.confidence:.2f}")
        print(f"account    {email or '(none detected)'}")

        if outcome is classify_mod.Outcome.UNKNOWN:
            print("\nSubmission status is UNDETERMINED. Check the response sheet.")

        return int(decide_exit(outcome))
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the test to verify it passes**

```bash
python3 -m unittest tests.test_fire -v
```

Expected: `Ran 6 tests` … `OK`

- [ ] **Step 5: Verify end to end against F1**

F1 has limit-to-1 off, so this is repeatable. If Task 9 left it on, turn it off first.

```bash
cd /Users/supa/projects/active/fastform
python3 -m fastform.fire --url '<F1_VIEWFORM_URL>' --no-browser
echo "exit=$?"
```

Expected: `outcome    RECORDED`, an elapsed time in the low hundreds of milliseconds, and `exit=0`.

Confirm a new row appeared in F1's Responses tab. **This is the real check** — the classifier saying `RECORDED` is not proof on its own.

- [ ] **Step 6: Verify the gap path**

```bash
python3 -m fastform.fire --url '<F3_VIEWFORM_URL>' --no-browser
echo "exit=$?"
```

Expected: a `GAPS:` listing (F3 has questions your answer bank does not cover, such as `Rate your confidence`) and `exit=6`. Nothing was submitted.

- [ ] **Step 7: Verify the blocker path**

```bash
python3 -m fastform.fire --url '<F4_VIEWFORM_URL>' --no-browser
echo "exit=$?"
```

Expected: a `BLOCKED:` line naming the file upload, and `exit=6`. Nothing was submitted.

- [ ] **Step 8: Run the whole suite**

```bash
python3 -m unittest discover -s tests -v
```

Expected: every test passes, `OK`.

- [ ] **Step 9: Update the README**

Replace `README.md` with:

```markdown
# fastform

Submits a Google Form fast, by POSTing directly to `formResponse` instead of
driving a browser.

Design: `docs/superpowers/specs/2026-08-05-fastform-design.md`
Plan: `docs/superpowers/plans/2026-08-05-fastform-phases-0-4.md`

## Setup

1. Sign into Google in Chrome.
2. Open any Google Form, DevTools → Network → copy the `Cookie:` request
   header, and paste it into `config/cookies.txt` (untracked).
3. Put your answers in `config/answers.toml`.

Verify the cookie works:

```bash
python3 -c "from fastform import cookies; print(cookies.verify(cookies.load()))"
```

Expected: `(True, 'your@email')`

## Use

```bash
python3 tools/dryrun.py --url <viewform-url>       # build the request, send nothing
python3 -m fastform.fire --url <viewform-url>      # fill and submit, once
```

`fire` submits exactly once and never retries. Exit codes: `0` recorded,
`1` rejected, `2` unparseable, `3` closed, `4` auth failed, `5` undetermined,
`6` gaps or blockers (nothing sent).

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Status

Spec Phases 0–4 complete. Calibration (Phase 5), retry discipline (Phase 6),
and the daemon with clipboard intake and the hold state (Phase 7) are not built.
```

- [ ] **Step 10: Commit**

```bash
git add fastform/fire.py tests/test_fire.py README.md
git commit -m "Add single-shot sender CLI"
```

---

## Done criteria

All of these must hold before this plan is considered complete:

1. `python3 -m unittest discover -s tests -v` passes with no failures.
2. `python3 tools/curl_diff.py --curl fixtures/f1-manual-submit.curl.txt --url <F1_URL>` reports `MISSING — none`.
3. `python3 -m fastform.fire --url <F1_URL>` exits `0` and a new row appears in F1's Responses tab.
4. `python3 -m fastform.fire --url <F4_URL>` exits `6` and reports the file upload as a blocker, without submitting.
5. No secrets are tracked. Verify with `git ls-files | grep -E 'cookies\.txt|\.curl\.txt'` — expected: no output. (`git status` would not reveal this; ignored files do not appear as untracked.)
6. F1 is left with **Limit to 1 response OFF** and **Accepting responses ON**, so it stays usable.

## What this plan does not build

Carried forward to the next plan, after calibration supplies the numbers:

- A second test form with limit-to-one permanently ON, needed by E3's overwrite comparison and not by this plan
- Experiments E3–E9 and the `calibrate.py` harness (spec Phase 5)
- `strategy.py`: retry, the timeout probe, stop conditions (spec Phase 6)
- `intake.py`, `tui.py`, `daemon.py`, `ARMED_HOLDING`, the confirm gate (spec Phase 7)
- Rehearsals (spec Phase 8)

Two things from the spec's ARMING section are also absent here, and `fire.py`
reports them rather than handling them:

- **URL normalization and short-link resolution.** `forms.gle` links, chat-paste
  punctuation, and redirect wrappers are not handled. Pass the full
  `docs.google.com/forms/d/e/.../viewform` URL. This belongs with `intake.py` in
  Phase 7; `fire.py` prints the redirect target so the failure is legible.
- **The multi-connection warm pool and heartbeat loop.** See the note in Task 10
  — a hand-run tool has no idle period to warm through.
