# fastform: answers scaffold — design

**Date:** 2026-08-06
**Status:** design, pending review

## Problem

Configuring answers today means hand-writing `config/answers.toml` blind: you
must know every question the form asks and craft `match` substrings that happen
to match the form's question text. A typo in a `match` string produces a silent
gap; a forgotten question produces a `GAPS` exit at run time. The account under
test renders Forms in Thai, so the `match` text you need is not text you can
easily type from memory.

`parse.py` already extracts every question with its exact `text`, `type`,
`required`, and `options`. We can generate the config *from the form*, so `match`
strings are exact and no question is missed. You then only supply values.

## Tool

A new `tools/scaffold.py`, same shape as `dryrun`/`calibrate`/`probe` (sys.path
bootstrap, reuses the pipeline, does not modify `fastform/`). It **only GETs**
the form — it never POSTs, so it appends no rows.

### Flow

1. `resolve_and_report(args.url)` — accepts a `forms.gle` link (exit
   `NOT_PARSEABLE` on `ResolveError`).
2. **Overwrite guard first, before any network:** if the output path exists and
   is non-empty and `--force` was not passed, refuse and exit `CONFIG` (7),
   naming `--force` and `-o`. Failing fast here means a mistake never costs a
   fetch and never clobbers existing answers.
3. Resolve the profile (`--profile` or `config/profile.toml`; unset → list
   accounts, exit `CONFIG`). Read cookies live from Chrome.
4. Open a warm connection, GET the form.
5. Auth check (`parse.requires_sign_in`) → exit `AUTH` (4) if signed out. This
   matters: the scaffold's `match` text must be the text `fire` will parse with
   the same account, so the fetch uses the same cookies and the same rendered
   (Thai) question text.
6. `parse.parse` → `FormSpec` (`NotParseable` → exit `NOT_PARSEABLE`).
7. Build the answers TOML (stub or interactive, below), write it to the output
   path, print a confirmation (path + how many answers).

### Stub mode (default)

For every non-blocker question, emit:

```toml
[[answer]]
# Q: <exact question text>  (<type label>, required|optional)
match = ["<exact question text>"]
value = ""   # one of: A, B, C     <- only for choice/dropdown/checkbox
```

Blocker questions (types the direct POST cannot fill — `spec.blockers`) are
emitted commented out, so they are visible but inert:

```toml
# BLOCKER — cannot be filled by a direct POST (<type label>): <question text>
```

You fill each `value = ""` and run `fire`.

### Interactive mode (`-i` / `--interactive`)

Same fetch and parse. Then, for each non-blocker question, prompt in the
terminal:

```
Full name: Jane Doe
Shirt size [S / M / L]: M
```

- **Single-select choice questions (multiple-choice, dropdown) validate against
  the options and re-prompt** on a value that is not one of them
  (case-insensitive match, writing back the option's canonical spelling).
  Free-text questions accept any input. The value shape for any multi-select
  question follows `match.py`'s model (confirmed when the plan is written; if
  `match` treats it as a blocker, it is commented out like any other blocker).
  An empty answer to an optional question is allowed (skipped); an empty answer
  to a required question re-prompts.
- Blocker questions are announced and skipped (`(skipped — file upload can't be
  submitted directly)`).

After the last prompt, the completed `answers.toml` is written with real values
in place of `value = ""`.

### CLI

```
-u, --url          (required) viewform or forms.gle URL
-p, --profile      Chrome profile; overrides config/profile.toml
-o, --out          output path (default config/answers.toml)
-i, --interactive  prompt for each value instead of writing blank stubs
--force            overwrite a non-empty output file
```

## Structure for testability

- `type_label(t: int) -> str` — pure; Forms type int → human label, fallback
  `"type N"`.
- `toml_escape(s: str) -> str` — pure; escape `\` and `"`, collapse newlines to
  spaces, for safe embedding in a TOML basic string.
- `stub_block(question) -> str` and `filled_block(question, value) -> str` —
  pure; render one `[[answer]]` block (or a commented blocker line).
- `render_scaffold(spec, values=None) -> str` — pure; assemble the whole file
  from a `FormSpec`, using `values` (a dict keyed by `entry_id`) when present
  (interactive) or blank stubs when `None` (stub mode).
- `fill_interactively(questions, *, input_fn, print_fn) -> dict` — the prompt
  loop with the clock/IO seam injected (`input_fn`, `print_fn`), so validation
  and re-prompt are tested with scripted input and no real terminal.
- `refuse_existing(path, force) -> bool` — the overwrite guard, testable against
  temp files.
- `main(argv=None) -> int` — wiring; reuses `fire.ExitCode`.

## Testing (all offline)

- `type_label`, `toml_escape`, `stub_block`, `filled_block`, `render_scaffold`
  as pure-function tests.
- `render_scaffold` against a committed viewform fixture (`f3`/`f4`, as the
  dryrun tests do): parse the fixture → assert the output contains each
  question's text, `value = ""`, an options comment for a choice question, and a
  commented `# BLOCKER` line for a blocker.
- `fill_interactively` with a scripted `input_fn`: a good choice value is
  accepted; a bad one re-prompts then accepts; a free-text value passes through;
  an empty required answer re-prompts; an empty optional answer is skipped.
- `refuse_existing`: true for a non-empty file without force, false with force
  or for a missing/empty file.
- `main(["--help"])` smoke: lists the flags.

No network, no real terminal, no real Chrome.

## Non-goals (YAGNI)

- No merging into an existing `answers.toml` — scaffold writes a fresh file
  (the `--force` guard protects the old one).
- No writing of values for blocker questions — they cannot be submitted
  directly, so they stay commented out.
- Interactive mode does not itself fire; it only writes the config.

## Success criteria

- `python3 tools/scaffold.py -u <url>` writes a `config/answers.toml` whose
  `match` strings are the form's exact question text and whose values are blank,
  with choice options and blockers annotated — proven by an offline fixture
  test.
- `-i` produces the same file with values filled from prompts, re-prompting on
  an invalid choice — proven by an injected-input test.
- An existing non-empty output file is never overwritten without `--force`.
- The tool only GETs; no POST, no row appended. `fire`/`race` untouched.
