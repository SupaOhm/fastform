"""Google auth cookies: read them live from Chrome, or from a stored header.

A Cookie header captured by hand dies within minutes — Chrome rotates
`__Secure-1PSIDTS` continuously, and the snapshot stops authenticating once it
does (measured: dead across all of Google within twenty minutes). So the
default source is `cookie_header_from_chrome()`, which decrypts Chrome's live
store at call time. `load()`/`stored_header()` is the supported **stored**
auth backend — the Windows default (live reads have no decrypt path there)
and the documented portable/CI path elsewhere — reached via
`acquire_cookie_header`, not merely a manual fallback.
"""

import hashlib
import http.client
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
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

    Limitation: any HTTP 200 response is treated as signed in. A captcha or
    "unusual traffic" interstitial served with status 200 would be
    misread as an authenticated session -- this function does not attempt
    to detect that case.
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


class LiveUnsupported(ChromeCookieError):
    """Live-read is not available on this OS (Windows)."""


class StoredCredentialMissing(ChromeCookieError):
    """No pasted credential in config/cookies.txt."""


def stored_header(path: Path | None = None) -> str:
    """Return a pasted Cookie header from config/cookies.txt.

    This is paste-only: the caller must update the file manually.
    No refresh or network call happens here.
    """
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
    """Verify a pasted Cookie header from config/cookies.txt.

    Returns (signed_in, email_if_found).
    """
    return verify(stored_header(path))


@dataclass
class ChromeProfile:
    name: str
    path: Path
    google_cookies: int


@dataclass
class LiveConfig:
    chrome_root: Path
    iterations: int
    secret_fn: "Callable[[], str]"


def _macos_secret() -> str:
    return keychain_secret()


def _linux_secret(*, run=subprocess.run) -> str:
    """Chrome's Linux encryption password: from the Secret Service if present,
    else the hardcoded "peanuts" used for v10 cookies with no keyring."""
    try:
        proc = run(
            ["secret-tool", "lookup", "application", "chrome"],
            capture_output=True, text=True, timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return "peanuts"
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return "peanuts"


def _live_config(platform: str) -> LiveConfig:
    """Per-OS parameters for reading Chrome's live cookie store.

    macOS and Linux encrypt their cookie DB the same way (AES-128-CBC via
    PBKDF2), but with different iteration counts and different secret
    sources. Windows uses DPAPI instead — a different mechanism entirely — so
    it isn't a live-read backend here.
    """
    if platform == "darwin":
        return LiveConfig(CHROME_ROOT, _ITERATIONS, _macos_secret)
    if platform.startswith("linux"):
        return LiveConfig(
            Path.home() / ".config/google-chrome", 1, _linux_secret
        )
    raise LiveUnsupported(
        'live-read is unsupported on this OS — set [auth] method = "stored" '
        "in config/profile.toml"
    )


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


def derive_key(secret: str, iterations: int = _ITERATIONS) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha1", secret.encode(), _SALT, iterations, _KEY_LENGTH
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


def _decrypt_profile(chosen: ChromeProfile, cfg: LiveConfig | None = None) -> str:
    cfg = cfg or _live_config(sys.platform)
    key = derive_key(cfg.secret_fn(), cfg.iterations)
    jar: dict[str, str] = {}
    for name, blob in _read_cookies(chosen.path / "Cookies"):
        value = decrypt_value(blob, key)
        if value is not None:
            jar.setdefault(name, value)
    if not jar:
        raise ChromeCookieError(f"decrypted no cookies from profile {chosen.name!r}")
    return "; ".join(f"{k}={v}" for k, v in jar.items())


def cookie_header_from_chrome(profile: str, cfg: LiveConfig | None = None) -> str:
    """Build a Cookie header from a named Chrome profile's live store.

    `profile` is required, not optional. A machine can have several Chrome
    profiles signed into different Google accounts, and cookie count — the only
    thing distinguishing them without a network call — is not a basis for
    choosing which identity submits. Pick with `resolve_accounts()` once, pin
    the name in config, and pass it here.

    Read at call time, never cached: Chrome rotates __Secure-1PSIDTS
    continuously, and a header captured twenty minutes ago no longer
    authenticates anywhere on Google.

    `cfg` is the per-platform live-read config (Chrome root, KDF iterations,
    secret source); it defaults to whatever `_live_config(sys.platform)`
    resolves to, which is macOS's config unchanged for every existing caller.
    """
    cfg = cfg or _live_config(sys.platform)
    profiles = list_profiles(cfg.chrome_root)
    if not profiles:
        raise ChromeCookieError(f"no Chrome profile with Google cookies under {cfg.chrome_root}")
    chosen = next((p for p in profiles if p.name == profile), None)
    if chosen is None:
        names = ", ".join(p.name for p in profiles)
        raise ChromeCookieError(f"no profile named {profile!r}; found: {names}")
    return _decrypt_profile(chosen, cfg)


def resolve_accounts(root: Path | None = None) -> list[tuple[ChromeProfile, str | None]]:
    """Pair each profile with the Google account it is signed into.

    A setup-time helper, not a hot-path call: it makes one authenticated GET per
    profile. Cookie count tells the operator nothing about *which* account a
    profile holds; this turns "Profile 6" into an email they can recognise. A
    profile whose cookies no longer authenticate resolves to None.
    """
    try:
        cfg = _live_config(sys.platform)
    except LiveUnsupported:
        return []
    resolved = []
    for prof in list_profiles(root):
        try:
            _, email = verify(_decrypt_profile(prof, cfg))
        except ChromeCookieError:
            email = None
        resolved.append((prof, email))
    return resolved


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
    auth = data.get("auth")
    method = auth.get("method", "") if isinstance(auth, dict) else ""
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
