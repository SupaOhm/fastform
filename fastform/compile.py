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
