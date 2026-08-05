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
