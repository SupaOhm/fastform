# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## graphify

Knowledge graph at `graphify-out/`. Use before browsing source files.

- `graphify query "<question>"` — scoped subgraph for codebase questions
- `graphify path "<A>" "<B>"` — relationships between two nodes
- `graphify explain "<concept>"` — focused concept breakdown
- `graphify-out/wiki/index.md` — broad navigation (if exists)
- `graphify-out/GRAPH_REPORT.md` — broad architecture review only
- After modifying code: `graphify update .` (AST-only, no API cost)

## Before writing code

Invoke the `karpathy-guidelines` skill (`/karpathy-guidelines`) when writing,
reviewing, or refactoring code here: minimum code that solves the problem,
surgical changes that trace to the request, surface assumptions rather than
guess, and define a verifiable success criterion before starting. This suits
this codebase — its correctness rests on measured facts, so changes should be
narrow and evidence-driven.

## What this is

A tool that submits a Google Form fast by POSTing directly to `.../formResponse`
instead of rendering and filling the page in a browser (~300ms vs 2–5s).
macOS/Linux for live cookie reads; stored (paste-once) auth on any OS incl.
Windows. Python 3.11+ (developed on 3.14), **stdlib only** — no third-party
packages anywhere in `fastform/`. Tests use `unittest`, not pytest.

## Platform Constraints

Cross-platform by design, not macOS-only. `cookies.py` live-reads Chrome's
cookie store on macOS (Keychain secret) and Linux (`secret-tool`), and defaults
Windows to the stored (paste-once) auth method since there is no live-read
backend for it; `fire.py` opens the browser fallback with `open` (macOS),
`xdg-open` (Linux), or `cmd /c start` (Windows). When adding or reviewing
features, explicitly note any OS-specific assumptions and keep them isolated
behind a platform check rather than scattered through modules.

## Commands

```bash
# Full test suite (no network — local server for transport, fixtures for the rest)
python3 -m unittest discover -s tests -v

# One test module / one test
python3 -m unittest tests.test_classify -v
python3 -m unittest tests.test_classify.TestClassifyRealFixtures.test_success_is_recorded

# Run the tool (primary entrypoint; see README Status for the others).
python3 -m fastform.fire --url <viewform-url> --profile "Profile 1"

# List signed-in Chrome profiles and their accounts (setup-time helper)
python3 -c "from fastform import cookies; [print(f'{p.name}: {e}') for p,e in cookies.resolve_accounts()]"
```

Runnable entrypoints: `fastform/fire.py` (primary, single-shot submit) and
`fastform/race.py` (scheduled multi-attempt), plus the `tools/` scripts —
`dryrun`, `calibrate`, `probe`, `scaffold`, `auth-check`.

## Authoritative design docs

`docs/superpowers/specs/2026-08-05-fastform-design.md` (design + rationale) and
`docs/superpowers/plans/2026-08-05-fastform-phases-0-4.md` (task-by-task build).
**Read these before non-trivial changes** — they carry the reasoning and the
measured evidence behind decisions that otherwise look arbitrary. Built and
tested: the pipeline below + `fire` (Phases 0–4), plus `race` (scheduled
multi-attempt), `dryrun`, `calibrate`, `probe`, and `scaffold`. Out of scope by
decision: the clipboard/hold daemon (`intake.py`/`tui.py`/`daemon.py`) and
experiment E6 — see
`docs/superpowers/specs/2026-08-11-daemon-scope-closure-design.md`. Cookie
auto-refresh is a measured no-go: RotateCookies returns only the `*SIDCC`
cookies, never the expiring `__Secure-1PSIDTS`. See `README.md` Status for the
current, authoritative list.

## Architecture: a pure pipeline behind two orchestrators

Data flows through independent modules, each a pure-ish function of its input.
`fire.py` and `race.py` each independently wire the pipeline together and
decide whether to send — `race` is a second orchestrator, not a caller of
`fire`. This separation is deliberate — every stage is testable with no
network.

```
resolve.py   forms.gle short link          -> resolved viewform URL
cookies.py   Chrome cookie store           -> Cookie header string
parse.py     form HTML                     -> FormSpec (+ sign-in state, hidden inputs)
match.py     FormSpec + answers.toml       -> FilledForm (pairs, gaps, blockers, confidence)
compile.py   FilledForm                    -> RequestBlob (body + headers)
transport.py RequestBlob                   -> Response (one warm connection, reused)
classify.py  Response bytes                -> Outcome enum
fire.py      orchestrates all the above; single-shot send, no retry
race.py      orchestrates all the above; scheduled, bounded multi-attempt send
```

Boundaries that matter: `parse` makes no policy decisions and no network calls;
`transport` doesn't know what a form is; `classify` is a pure function over
`(status, location, body)`; whether to send is decided independently by `fire`
(single-shot) and `race` (bounded retry, its own guards). Keep it that way.

## Non-obvious facts about Google Forms (all measured, not assumed)

These were established empirically against a real form and are the reason the
code looks the way it does. Changing code that touches them without re-measuring
will reintroduce bugs that already cost real debugging:

- **Captured cookie headers die in minutes.** Chrome rotates `__Secure-1PSIDTS`
  continuously; a copied header is dead across all of Google within ~20 min. So
  `cookies.py` reads Chrome's store **live at call time** (Keychain secret →
  PBKDF2-HMAC-SHA1 → AES-128-CBC via an `openssl` subprocess). Never cache a
  header. `cookies.load()`/`stored_header()` (static file, reached via
  `acquire_cookie_header`) is the supported **stored** auth backend — the
  Windows default and the documented portable/CI path, not merely a manual
  fallback.
- **The POST needs `token` and `tag`** — per-page-load hidden inputs, and they
  are **HTML-escaped in the page** (unescape before re-encoding, or you get a
  400 that looks like an auth bug). Not reCAPTCHA; scraped by `parse.py`.
  `compile.build()` raises `MissingToken` rather than send a doomed request.
- **A signed-out form returns HTTP 200 with the full structure** — it does _not_
  redirect. Detected by the `data-sign-in-to-continue="true"` attribute; `fire`
  checks this _before_ parsing/sending. Parsing succeeding proves nothing about
  being authenticated.
- **The classifier keys on the `<form>` element, not `FB_PUBLIC_LOAD_DATA_`.**
  That marker is present on the success page AND the rejection page. A closed
  form is a 302 to `/closedform`. `classify` inspects the redirect Location, so
  callers must not follow redirects blind. Success requires a positive marker
  (`vHW8K` / "has been recorded"), never mere absence of a form.
- **There is no server-side duplicate protection.** No `fbzx` dedupe; "limit to
  1 response" does not bind a direct POST; there is no already-responded state.
  Every accepted POST appends a row.

## Safety invariants (do not weaken)

- **`fire` is single-shot: exactly one `conn.send(blob)`, no retry path.** Because
  there is no server-side dedupe, the client's `RECORDED` stop is the _only_
  thing preventing a duplicate submission. A false `REJECTED` (which an earlier
  classifier produced) invites a retry — the worst failure mode.
- **The Chrome profile is required; the tool refuses to guess.** A machine can
  have several profiles on different accounts, and the wrong one submits as the
  wrong person. Unset → list accounts, exit 7, send nothing. Set it in
  `config/profile.toml` (`[chrome] profile = "..."`).
- **Classify by structure/attributes, not user-facing strings.** Pages render in
  the account's UI language (the test account is Thai). String markers are a
  secondary check at most.

## Testing conventions

- **Captured response fixtures in `fixtures/` are ground truth.** `resp-*.bin`
  are real POST responses; the classifier's rules were derived from them. If a
  fixture and the code disagree, the fixture is right — do not weaken a test to
  match the code. `f3`/`f4` viewform fixtures are synthetic but structurally
  faithful (see `fixtures/README.md`); `f1` is a real capture.
- **No network in any test.** Transport is tested against a local `http.server`;
  the cookie-decrypt test round-trips through a local `openssl`; nothing reads
  the real Chrome store or the public internet.
- Fixtures were scrubbed of the real account email before being committed to the
  (public) repo. Keep new fixtures clean the same way.

## Documentation Expectations

Every feature PR must update user-facing docs in the same change. Markdown is
the largest surface area in this repo — treat docs edits as part of "done", not
a follow-up.

## Post-Merge Checklist

After a feature branch merges to main: delete the local and remote branch, pull
latest main, and confirm docs (README + relevant `docs/` pages) reflect the new
feature before starting the next task.

## Repo Metadata

Keep the GitHub About description and topics in sync with the README. Use
`gh repo edit` for changes and verify with
`gh repo view --json description,repositoryTopics`.
