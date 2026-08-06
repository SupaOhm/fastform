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
        try:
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
        except (IndexError, TypeError, KeyError) as exc:
            raise NotParseable(f"unexpected item shape: {exc}") from exc

    return FormSpec(
        form_id=form_id,
        action_path=f"/forms/d/e/{form_id}/formResponse",
        page_count=page_count,
        questions=questions,
        hidden=hidden_inputs(html),
    )
