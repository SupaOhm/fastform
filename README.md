# fastform

Submits a Google Form fast, by POSTing directly to `formResponse` instead of
driving a browser. A rendered fill takes 2–5s; the direct POST is ~300ms.

- Design: `docs/superpowers/specs/2026-08-05-fastform-design.md`
- Plan: `docs/superpowers/plans/2026-08-05-fastform-phases-0-4.md`

Stdlib only, Python 3.11+ (developed on 3.14). macOS.

## Setup

1. **Sign into Google in Chrome.** The tool reads cookies from Chrome's own
   cookie store at run time — it does not use a captured header, because Chrome
   rotates the session token every few minutes and a copied header dies fast.

2. **Choose which Chrome profile submits.** A machine can have several profiles
   on different accounts, and the tool refuses to guess. List them:

   ```bash
   python3 -c "from fastform import cookies; [print(f'{p.name}: {e}') for p,e in cookies.resolve_accounts()]"
   ```

   Then pin one in `config/profile.toml`:

   ```toml
   [chrome]
   profile = "Profile 1"
   ```

   (Or pass `--profile "Profile 1"` on the command line.)

3. **Put your answers in `config/answers.toml`.** Each entry matches a question
   by text and supplies a value:

   ```toml
   [[answer]]
   match = ["full name", "your name"]
   value = "Your Name"
   ```

On first run macOS may prompt to let the tool read "Chrome Safe Storage" from
the Keychain — approve it, and do so well before you need to move fast.

## Use

```bash
# Build the request and print it, sending nothing:
python3 tools/dryrun.py --url <viewform-url>

# Fill and submit, exactly once:
python3 -m fastform.fire --url <viewform-url>
```

Pass the full `https://docs.google.com/forms/d/e/.../viewform` URL. Shortened
`forms.gle` links are not resolved yet.

`fire` submits **once** and never retries — there is no server-side duplicate
protection, so the single send is deliberate. Exit codes:

| Code | Meaning |
|------|---------|
| 0 | Recorded (or already responded) |
| 1 | Rejected — payload wrong |
| 2 | Not parseable — closed, deleted, or a redirect |
| 3 | Form is closed |
| 4 | Auth failed — that Chrome profile is not signed in |
| 5 | Undetermined — check the response sheet |
| 6 | Gaps or blockers — nothing sent |
| 7 | Config — no profile set, or cookies unreadable |

## Tests

```bash
python3 -m unittest discover -s tests -v
```

No network: the transport tests use a local server, and everything else runs
against committed fixtures.

## Status

Design Phases 0–4 complete: cookies, parse, match, compile, classify,
transport, and the single-shot `fire` CLI, verified end to end against a real
form. Not yet built: calibration (Phase 5), retry discipline (Phase 6), and the
daemon with clipboard intake and the hold state (Phase 7).
