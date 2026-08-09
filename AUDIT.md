# fastform — Repository Audit

**Date:** 2026-08-08
**Method:** 5 parallel read-only audits (platform assumptions, secrets/config, test coverage, dependency health, dead code & doc drift). Every finding carries a `file:line` citation. No code was changed.

**Headline:** The code is in good shape — stdlib-only holds, no committed secrets, platform gating in `cookies.py` is correct. The two real risks are (1) the highest-blast-radius code (the actual network POST in `fire.py` and `race.py`) has **no test coverage**, and (2) `CLAUDE.md` has drifted badly — 5 factually false claims that would mislead anyone editing the repo.

**Test suite note:** `python3 -m unittest discover -s tests` currently reports **217/218**, with 1 failure caused by a test depending on the now-gitignored `config/answers.toml` (see M1). Out-of-the-box the suite is not green.

---

## Prioritized backlog

### CRITICAL

| # | Severity | Effort | Location | Fix |
|---|----------|--------|----------|-----|
| C1 | critical | ~2–3h | `fastform/fire.py:129-195` (the `conn.send` at `:183`, classify at `:184`) | No test drives `fire.main()` through GET→parse→match→compile→**send**→classify. Add an integration test (mock `WarmConnection`/`compile.build`, or local `http.server` like `test_transport.py`) asserting **exactly one** `send()`, correct outcome→exit-code wiring, and each branch: `NotParseable` (`:148-158`), `blockers` (`:162-167`), `gaps` no-`--force` (`:169-174`), `MissingToken` (`:178-181`), `OSError` (`:196-204`). This is the single-shot path whose RECORDED stop is the only guard against a duplicate row. |
| C2 | critical | ~1–2h | `fastform/race.py:133-163` (`_attempt`) | `_attempt()` — the deliberately multi-shot GET→POST cycle — is called by zero tests; only the fake-`attempt()` decision tables are covered. Drive it with a mocked `conn` through each branch: auth (`:142`), `NotParseable`→NOT_OPEN (`:146-147`), `MissingToken`→NOT_OPEN (`:156-157`), `OSError`→UNKNOWN (`:161-162`), and a real classify. An off-by-one here turns polling into a duplicate POST. |

### HIGH

| # | Severity | Effort | Location | Fix |
|---|----------|--------|----------|-----|
| H1 | high | ~20m | `fastform/fire.py:65-72` (`open_in_browser`), called `:126-127` | Uses the macOS-only `open` binary with no platform gate; on Linux/Windows it raises `FileNotFoundError`, swallowed by `except OSError: pass`, so the documented browser fallback silently never opens. Gate on `sys.platform` → `open`/`xdg-open`/`os.startfile`, or document it as macOS-only. |
| H2 | high | ~1–2h | `fastform/cookies.py:270-280` (`_decrypt_profile`), `:182-196` (`keychain_secret`) | The profile-selection→decryption→Cookie-header-assembly path has no success-path test (jar-building / first-wins-on-duplicate at `:277` untested). Wrong-account submission is the domain risk. Add a test injecting `LiveConfig(secret_fn=...)` — the signature already supports it. |
| H3 | high | ~30m | `CLAUDE.md` (5 false claims, one file) | Stale doc actively misleads any editor. Fix all five: (a) `:55-56` "`tools/dryrun.py` was never built" — it exists (`tools/dryrun.py:1-156`) with tests; (b) `:48,:56` "the only entrypoint" — there are 7 (`race.py:267`, `dryrun:154`, `calibrate:166`, `probe:224`, `scaffold:229`, `auth-check:20`); (c) `:63-65` "only Phases 0–4 built" — race/calibrate/probe/scaffold shipped (see `README.md:250-265`); (d) `:29,:32-36` "macOS only" — macOS/Linux live + any-OS stored (`cookies.py:147-179`); (e) `:70,:80,:85` "wired only in `fire.py`" — `race.py` is a second orchestrator that also decides to send. Also add `race.py`/`resolve.py` to the pipeline diagram (`:73-81`). |

### MEDIUM

| # | Severity | Effort | Location | Fix |
|---|----------|--------|----------|-----|
| M1 | medium | ~30m | test depends on gitignored `config/answers.toml` | Suite is 217/218 out of the box because a test reads the real (now-gitignored) config. Point the test at a fixture/`tempfile`, not the live config, so a fresh clone is green. |
| M2 | medium | ~30m | `fastform/fire.py:104-124` | `NoProfile` / `LiveUnsupported` / generic `ChromeCookieError` preamble branches untested at `fire.main()` level (only `StoredCredentialMissing`+`AuthExpired` covered, `test_fire.py:61-79`). Wrong exit code misdirects the operator. Add the three cases. |
| M3 | medium | ~5m | `README.md:260` | "resolved automatically across all four entrypoints" — it's six (`fire:88`, `race:191`, `dryrun:61`, `probe:169`, `calibrate:110`, `scaffold:159`). Change "four" → "six". |
| M4 | medium | ~10m | `fastform/cookies.py:7`, `CLAUDE.md:98` | Both describe `load()` as "manual override" only; it's the primitive under `stored_header()` — the documented stored-auth backend and Windows default. Reword. |
| M5 | medium | ~15m | `fastform/classify.py:74` | Untested combinatorial branch: `CLOSED_MARKER` present **with** `LOAD_DATA` also present (closed-page detector must not misfire on a page mentioning "closedform" that still carries `FB_PUBLIC_LOAD_DATA_`). Cheap fixture to add. |

### LOW

| # | Severity | Effort | Location | Fix |
|---|----------|--------|----------|-----|
| L1 | low | ~15m | `fastform/classify.py:45` (`Outcome.ALREADY_RESPONDED`) + maps at `fire.py:39`, `race.py:85`, `calibrate.py:45` | Unreachable from `classify()` — no branch returns it (confirmed by `fixtures/README.md` + `CLAUDE.md:112-113`: "no already-responded state"). Either delete the member+mappings or comment it as an intentional defensive branch. |
| L2 | low | ~5m | `fastform/parse.py:14,18,21,22` | `TYPE_PARAGRAPH`/`TYPE_LINEAR_SCALE`/`TYPE_DATE`/`TYPE_TIME` defined, never referenced (siblings are). `scaffold.py`'s `TYPE_LABELS` re-encodes them as raw ints — likely unfinished wiring. Wire in or delete. |
| L3 | low | ~5m | `fastform/cookies.py:182` (`keychain_secret`), `fastform/fire.py:65` (`open_in_browser`) | Public names called only within their own module. Underscore-prefix if not intended as API. |
| L4 | low | ~10m | `tools/calibrate.py:71-81` (`_one_sample`) | The real send-cycle in the (opt-in, `--yes`-gated) calibration tool is untested. Affects measurement accuracy, not submission safety. |
| L5 | low | n/a | `fastform/cookies.py:23-26` | Hardcoded "Macintosh" User-Agent sent from any host OS. Google Forms doesn't gate on it; cosmetic only. |
| L6 | low | n/a | `fastform/cookies.py:214-218` | Runtime dependency on `openssl` CLI (+ macOS `security`) behavior — an OpenSSL default-flag change is the one silent-break surface for live decryption. Deliberate (stdlib has no AES); note for monitoring. |
| L7 | low | n/a | git commit author metadata | Real email `ohm.supakornth@…` is visible in the public repo's commit history. Normal Git, unfixable by `.gitignore`; noted for awareness. Rewriting history is the only remedy and usually not worth it. |

---

## What audited clean

- **Dependencies:** stdlib-only claim **holds** — zero third-party imports, no manifests, Python 3.11+ floor justified solely by `tomllib`. No deprecated stdlib modules in use.
- **Secrets:** no committed credentials; `config/*` tracked files are `.example` templates only; fixtures scrubbed of the real email; API keys in fixtures are Google's own public client keys; no env vars read anywhere; `dryrun.py:23-30` redacts the cookie before printing.
- **Platform (`cookies.py`):** OS gating is correct and complete — `darwin`/`linux`/else→`LiveUnsupported`, Windows defaults to `stored`, `resolve_accounts()` degrades gracefully.
- **Pure decision functions:** `classify`, `match`, `parse`, `compile`, and `race`'s stop-tables are thoroughly tested against real fixtures.
- **No unused imports or orphaned functions** at AST level; the exported surface is genuinely consumed.
