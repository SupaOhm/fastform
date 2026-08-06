# answers.toml scaffold — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `tools/scaffold.py` that generates `config/answers.toml` from the form itself — exact `match` strings, blank values (or interactively filled), choice options and blockers annotated.

**Architecture:** New tool like `dryrun`/`probe` (sys.path bootstrap, reuses the pipeline, does not modify `fastform/`). GET-only. Pure rendering functions plus an injected-IO interactive prompt, wired in `main`.

**Tech Stack:** Python 3.11+ stdlib only, `unittest`. Reuses `fastform.parse`, `fastform.match`, `fastform.cookies`, `fastform.resolve`, `fastform.transport`, `fastform.fire`.

## Global Constraints

- **Stdlib only**; **Python 3.11+**; tests use `unittest`, no pytest.
- **No network in any test** — parse committed fixtures; inject IO for prompts.
- **GET-only** — the tool never POSTs; `fire`/`race` are untouched.
- **Never overwrite a non-empty output file without `--force`**, checked before any network.
- Reuse `fastform.parse` constants (`TYPE_*`, `BLOCKER_TYPES`, `CHOICE_TYPES`, `TYPE_SECTION`) and `fastform.match._resolve_choice` for choice validation — do not re-derive them.

## Data model (verified against `fastform/parse.py` and `fastform/match.py`)

- `Question`: `entry_id, text, type, required, options`.
- Types: `0` short, `1` paragraph, `2` multiple-choice, `3` dropdown, `4` checkboxes, `5` linear-scale, `7` grid, `8` section, `9` date, `10` time, `13` file-upload.
- `BLOCKER_TYPES = {13, 7}` (file-upload, grid). `CHOICE_TYPES = {2, 3, 4}`.
- `answers.toml` entry shape: `match = [...]`, optional `regex`, `value = "..."`.
- A choice `value` is a single option string; `match._resolve_choice(value, options)` returns the canonical option or `None`.

---

### Task 1: Rendering core

**Files:**
- Create: `tools/scaffold.py`
- Test: `tests/test_scaffold.py`

**Interfaces:**
- Produces: `type_label`, `toml_escape`, `stub_block`, `blocker_line`, `filled_block`, `render_scaffold`, `refuse_existing`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_scaffold.py`:

```python
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import scaffold  # noqa: E402

from fastform import parse  # noqa: E402

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def spec(name):
    body = (FIX / name).read_bytes()
    return parse.parse(body, "https://docs.google.com/forms/d/e/ID/viewform")


class TestTypeLabel(unittest.TestCase):
    def test_known_and_unknown(self):
        self.assertEqual(scaffold.type_label(0), "short text")
        self.assertEqual(scaffold.type_label(2), "multiple choice")
        self.assertEqual(scaffold.type_label(99), "type 99")


class TestTomlEscape(unittest.TestCase):
    def test_escapes_quotes_backslashes_newlines(self):
        self.assertEqual(scaffold.toml_escape('a"b\\c'), 'a\\"b\\\\c')
        self.assertEqual(scaffold.toml_escape("a\nb"), "a b")


class TestStubMode(unittest.TestCase):
    def setUp(self):
        self.out = scaffold.render_scaffold(spec("f3-viewform.html"))

    def test_has_exact_match_text(self):
        self.assertIn('match = ["What is your full name?"]', self.out)
        self.assertIn('match = ["Which city?"]', self.out)

    def test_blank_values(self):
        self.assertIn('value = ""', self.out)

    def test_choice_options_in_comment(self):
        self.assertIn("Bangkok, Chiang Mai, Phuket", self.out)

    def test_required_flag_shown(self):
        self.assertIn("required", self.out)
        self.assertIn("optional", self.out)


class TestBlockers(unittest.TestCase):
    def test_blocker_commented_out(self):
        out = scaffold.render_scaffold(spec("f4-viewform.html"))
        self.assertIn("# BLOCKER", out)
        self.assertIn("Upload your entry", out)
        # the blocker must not become a live [[answer]] with an entry to fill
        self.assertNotIn('match = ["Upload your entry"]', out)


class TestFilledMode(unittest.TestCase):
    def test_uses_values_by_entry_id(self):
        s = spec("f3-viewform.html")
        out = scaffold.render_scaffold(s, values={"111": "Jane Doe", "221": "Bangkok"})
        self.assertIn('value = "Jane Doe"', out)
        self.assertIn('value = "Bangkok"', out)
        # a question with no provided value is skipped in filled mode
        self.assertNotIn("Tell us about yourself", out)


class TestRefuseExisting(unittest.TestCase):
    def test_refuses_nonempty_without_force(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "answers.toml")
            Path(p).write_text("x", encoding="utf-8")
            self.assertTrue(scaffold.refuse_existing(p, force=False))
            self.assertFalse(scaffold.refuse_existing(p, force=True))

    def test_allows_missing_or_empty(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, "nope.toml")
            self.assertFalse(scaffold.refuse_existing(missing, force=False))
            empty = os.path.join(d, "empty.toml")
            Path(empty).write_text("", encoding="utf-8")
            self.assertFalse(scaffold.refuse_existing(empty, force=False))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run to verify it fails**

Run: `python3 -m unittest tests.test_scaffold -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'scaffold'`.

- [ ] **Step 3: Write the rendering core**

Create `tools/scaffold.py`:

```python
"""Generate config/answers.toml from a form's own questions (experiment: setup UX).

Fetches the form (GET only — never POSTs, appends no rows), reads its exact
questions via parse.py, and writes an answers.toml whose `match` strings are the
real question text. Stub mode leaves values blank; interactive mode (-i) prompts
for each. Reuses the pipeline; does not modify fastform/.
"""

import argparse
import sys
import urllib.parse
from pathlib import Path

# Running as `python3 tools/scaffold.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import cookies, match, parse, resolve  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.parse import BLOCKER_TYPES, CHOICE_TYPES, TYPE_SECTION  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402

TYPE_LABELS = {
    0: "short text", 1: "paragraph", 2: "multiple choice", 3: "dropdown",
    4: "checkboxes", 5: "linear scale", 7: "grid", 8: "section",
    9: "date", 10: "time", 13: "file upload",
}

HEADER = (
    "# Answer bank generated by tools/scaffold.py from the form's own questions.\n"
    "# Fill each value, then run fire. match strings are the exact question text;\n"
    "# see fastform/match.py for how they are scored.\n"
)


def type_label(t: int) -> str:
    return TYPE_LABELS.get(t, f"type {t}")


def toml_escape(s: str) -> str:
    """Escape a string for a TOML basic string; collapse newlines to spaces."""
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", " ")
        .replace("\r", " ")
    )


def _comment(q) -> str:
    req = "required" if q.required else "optional"
    return f"# Q: {q.text}  ({type_label(q.type)}, {req})"


def stub_block(q) -> str:
    suffix = f"   # one of: {', '.join(q.options)}" if q.options else ""
    return (
        f"[[answer]]\n"
        f"{_comment(q)}\n"
        f'match = ["{toml_escape(q.text)}"]\n'
        f'value = ""{suffix}'
    )


def filled_block(q, value: str) -> str:
    return (
        f"[[answer]]\n"
        f"{_comment(q)}\n"
        f'match = ["{toml_escape(q.text)}"]\n'
        f'value = "{toml_escape(value)}"'
    )


def blocker_line(q) -> str:
    return f"# BLOCKER — cannot be filled by a direct POST ({type_label(q.type)}): {q.text}"


def render_scaffold(spec, values=None) -> str:
    """Assemble the answers.toml. values=None -> blank stubs; dict -> filled.

    In filled mode, values is keyed by entry_id; questions absent from it are
    skipped (an unanswered optional). Blockers are commented out in both modes.
    """
    blocks = [HEADER]
    for q in spec.questions:
        if q.type == TYPE_SECTION:
            continue
        if q.type in BLOCKER_TYPES:
            blocks.append(blocker_line(q))
            continue
        if values is None:
            blocks.append(stub_block(q))
        else:
            v = values.get(q.entry_id)
            if v is None:
                continue
            blocks.append(filled_block(q, v))
    return "\n\n".join(blocks) + "\n"


def refuse_existing(path, force: bool) -> bool:
    """True if writing must be refused: a non-empty file exists and not --force."""
    p = Path(path)
    return p.exists() and p.stat().st_size > 0 and not force
```

- [ ] **Step 4: Run to verify it passes**

Run: `python3 -m unittest tests.test_scaffold -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/scaffold.py tests/test_scaffold.py
git commit -m "feat(scaffold): render answers.toml from a form's questions"
```

---

### Task 2: Interactive fill

**Files:**
- Modify: `tools/scaffold.py`
- Modify: `tests/test_scaffold.py`

**Interfaces:**
- Consumes: `match._resolve_choice`, `CHOICE_TYPES`, `BLOCKER_TYPES`, `TYPE_SECTION`.
- Produces: `fill_interactively(questions, *, input_fn=input, print_fn=print) -> dict`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_scaffold.py` (before the `if __name__` block):

```python
class TestFillInteractively(unittest.TestCase):
    def _questions(self):
        return spec("f3-viewform.html").questions

    def test_freetext_and_valid_choice(self):
        # Answers in question order; 'Bangkok' is a valid city option.
        answers = iter([
            "Jane Doe",      # full name (required short)
            "hi there",      # tell us about yourself (optional paragraph)
            "Bangkok",       # which city (required multiple choice)
            "Medium",        # pick your sizes (optional checkboxes)
            "Design",        # choose a department (required dropdown)
            "4",             # rate confidence (required linear scale, options 1-5)
            "2026-08-06",    # preferred date (optional)
            "17:59",         # preferred time (optional)
        ])
        values = scaffold.fill_interactively(
            self._questions(), input_fn=lambda _p: next(answers), print_fn=lambda *_: None
        )
        self.assertEqual(values["111"], "Jane Doe")
        self.assertEqual(values["221"], "Bangkok")
        self.assertEqual(values["223"], "Design")

    def test_invalid_choice_reprompts(self):
        # 'Tokyo' is not a city option -> re-ask; then 'Phuket' is accepted.
        answers = iter([
            "Jane Doe", "", "Tokyo", "Phuket", "", "Small", "3", "", "",
        ])
        printed = []
        values = scaffold.fill_interactively(
            [q for q in self._questions() if q.entry_id in ("111", "221")],
            input_fn=lambda _p: next(answers),
            print_fn=printed.append,
        )
        self.assertEqual(values["221"], "Phuket")
        self.assertTrue(any("not one of" in m for m in printed))

    def test_empty_required_reprompts_optional_skipped(self):
        # full name (required) empty then filled; paragraph (optional) empty skipped.
        answers = iter(["", "Finally", ""])
        qs = [q for q in self._questions() if q.entry_id in ("111", "112")]
        printed = []
        values = scaffold.fill_interactively(
            qs, input_fn=lambda _p: next(answers), print_fn=printed.append
        )
        self.assertEqual(values["111"], "Finally")
        self.assertNotIn("112", values)  # optional left blank -> not written

    def test_blocker_skipped_with_notice(self):
        qs = spec("f4-viewform.html").questions  # has a file-upload blocker (413)
        answers = iter(["123", "a@b.com"])
        printed = []
        values = scaffold.fill_interactively(
            qs, input_fn=lambda _p: next(answers), print_fn=printed.append
        )
        self.assertNotIn("413", values)
        self.assertTrue(any("skipped" in m for m in printed))
```

- [ ] **Step 2: Run to verify it fails**

Run: `python3 -m unittest tests.test_scaffold -v`
Expected: FAIL — `fill_interactively` does not exist.

- [ ] **Step 3: Implement `fill_interactively`**

Append to `tools/scaffold.py` (after `refuse_existing`):

```python
def fill_interactively(questions, *, input_fn=input, print_fn=print) -> dict:
    """Prompt for each answerable question; return {entry_id: value}.

    Choice questions validate against their options (via match._resolve_choice)
    and re-prompt on a miss. An empty answer re-prompts if required, or is
    skipped if optional. Blockers and section breaks are skipped.
    """
    values = {}
    for q in questions:
        if q.type == TYPE_SECTION:
            continue
        if q.type in BLOCKER_TYPES:
            print_fn(f"(skipped — {type_label(q.type)} can't be submitted directly): {q.text}")
            continue
        label = q.text + (f" [{' / '.join(q.options)}]" if q.options else "")
        while True:
            raw = input_fn(f"{label}: ").strip()
            if not raw:
                if q.required:
                    print_fn("  required — please answer.")
                    continue
                break  # optional, left blank
            if q.type in CHOICE_TYPES and q.options:
                resolved = match._resolve_choice(raw, q.options)
                if resolved is None:
                    print_fn(f"  not one of: {', '.join(q.options)}")
                    continue
                raw = resolved
            values[q.entry_id] = raw
            break
    return values
```

- [ ] **Step 4: Run to verify it passes**

Run: `python3 -m unittest tests.test_scaffold -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/scaffold.py tests/test_scaffold.py
git commit -m "feat(scaffold): interactive fill with choice validation"
```

---

### Task 3: CLI wiring

**Files:**
- Modify: `tools/scaffold.py`
- Modify: `tests/test_scaffold.py`

**Interfaces:**
- Produces: `main(argv=None) -> int`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_scaffold.py`:

```python
import contextlib  # noqa: E402
import io  # noqa: E402

from fastform.fire import ExitCode  # noqa: E402


class TestCli(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            scaffold.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--profile", "--out", "--interactive", "--force"):
            self.assertIn(flag, out)

    def test_refuses_existing_before_network(self):
        # A non-empty --out without --force must exit CONFIG and touch no network.
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "answers.toml")
            Path(p).write_text("existing", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = scaffold.main(["-u", "https://x/viewform", "-o", p])
            self.assertEqual(code, int(ExitCode.CONFIG))
            self.assertIn("--force", buf.getvalue())
```

- [ ] **Step 2: Run to verify it fails**

Run: `python3 -m unittest tests.test_scaffold -v`
Expected: FAIL — `main` does not exist.

- [ ] **Step 3: Implement `main`**

Append to `tools/scaffold.py`:

```python
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/scaffold.py",
        description="Generate config/answers.toml from a form's questions. GET-only.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    ap.add_argument("-o", "--out", default="config/answers.toml", help="output path")
    ap.add_argument("-i", "--interactive", action="store_true",
                    help="prompt for each value instead of writing blank stubs")
    ap.add_argument("--force", action="store_true", help="overwrite a non-empty output file")
    args = ap.parse_args(argv)

    # Overwrite guard first — a mistake here must cost no fetch and clobber nothing.
    if refuse_existing(args.out, args.force):
        print(f"REFUSING to overwrite non-empty {args.out}. Pass --force, or -o to another path.")
        return int(ExitCode.CONFIG)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    profile = args.profile or load_profile()
    if not profile:
        print("NO PROFILE SET. Set [chrome] profile in config/profile.toml (or pass --profile).")
        try:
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
        return int(ExitCode.CONFIG)
    finally:
        conn.close()

    if parse.requires_sign_in(page.body):
        print(f"AUTH FAIL: the form loaded signed out for profile {profile!r}.")
        return int(ExitCode.AUTH)

    try:
        spec = parse.parse(page.body, args.url)
    except parse.NotParseable as exc:
        print(f"NOT PARSEABLE: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    if args.interactive:
        values = fill_interactively(spec.questions)
        text = render_scaffold(spec, values=values)
        answered = len(values)
    else:
        text = render_scaffold(spec)
        answered = sum(
            1 for q in spec.questions
            if q.type not in BLOCKER_TYPES and q.type != TYPE_SECTION
        )

    Path(args.out).write_text(text, encoding="utf-8")
    print(f"wrote {args.out} ({answered} answer(s)"
          f"{'' if args.interactive else ' — fill the value= lines'})")
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run to verify it passes**

Run: `python3 -m unittest tests.test_scaffold -v`
Expected: PASS.

- [ ] **Step 5: Run the full suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: all green.

- [ ] **Step 6: Commit**

```bash
git add tools/scaffold.py tests/test_scaffold.py
git commit -m "feat(scaffold): CLI wiring, overwrite guard, GET-only fetch"
```

---

### Task 4: Document scaffold in the README

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Rewrite Setup step 3 to point at scaffold**

The current Setup step 3 reads:

```
3. **Put your answers in `config/answers.toml`.** Each entry matches a question
   by text and supplies a value:

   ```toml
   [[answer]]
   match = ["full name", "your name"]
   value = "Your Name"
   ```
```

Replace with:

```
3. **Generate your answers file from the form.** Instead of hand-writing
   `match` strings, let scaffold read the form's real questions:

   ```bash
   # blank stubs — fill in the value = "" lines:
   python3 tools/scaffold.py -u <viewform-url>
   # or answer each question interactively:
   python3 tools/scaffold.py -u <viewform-url> -i
   ```

   It writes `config/answers.toml` with each question's exact text as the
   `match`, choice options listed, and unfillable questions (file upload, grid)
   commented out. It only reads the form — it submits nothing. It refuses to
   overwrite an existing answers file without `--force`. You can still hand-edit
   the result; each entry matches a question by text and supplies a value.
```

- [ ] **Step 2: Add scaffold to the Status built list**

After the `probe` / `forms.gle` bullets, add:

```
- **`scaffold`** — generate `answers.toml` from the form (stub or interactive).
```

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: README for the answers scaffold tool"
```

---

## Completion

After Task 4, use superpowers:finishing-a-development-branch: verify
`python3 -m unittest discover -s tests -v` is green, then present PR/merge
options.
