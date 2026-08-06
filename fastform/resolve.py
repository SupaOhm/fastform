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
        if urlsplit(current).netloc not in (SHORT_HOST, "docs.google.com"):
            raise ResolveError(f"{url} redirected off-site to {current}")

    raise ResolveError(f"{url} did not reach a Forms URL within {MAX_HOPS} hops")


def resolve_and_report(url: str, *, print_fn=print, connection_factory=_default_factory) -> str:
    """resolve_short_link, printing one line when the URL actually changed."""
    resolved = resolve_short_link(url, connection_factory=connection_factory)
    if resolved != url:
        print_fn(f"resolved  {url} -> {resolved}")
    return resolved
