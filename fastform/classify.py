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
