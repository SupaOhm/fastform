# Audit Remediation — Engineering Spec

**Date:** 2026-08-08
**Source:** `AUDIT.md` (5-agent repository audit) + three challenge reviews (C1/C2 test design, H2 cookie behavior, L1/L2 cleanup).
**Status:** design only — no code to be written until this spec is approved and turned into an implementation plan.

---

## 1. Objective and success criteria

### Objective

Close the audit's real risks — the untested network-POST control flow that guards against duplicate submissions, the untested cookie-header assembly that guards against wrong-account submission, one genuine cross-platform bug, a non-green fresh checkout, and documentation that actively misleads — **without changing runtime behavior anywhere except the one confirmed bug**, and **without broad refactors or speculative deletions**.

### Success criteria (all must hold at the end)

1. **Green fresh checkout.** A clean `git clone` followed by `python3 -m unittest discover -s tests` passes with **zero** failures/errors. No test depends on a gitignored or machine-local file. (Today: 1 error — see M1.)
2. **Duplicate-submission invariant is executable.** A test exists that fails if `fire.main()` ever issues more than one `conn.send()`, or issues a send on a branch that must not send. Introducing a retry loop around the send must turn this test red.
3. **Wrong-account invariant is executable.** A test exists that fails if the Cookie header is assembled from any profile other than the one requested.
4. **No real external submission in any test.** Every new test runs fully offline — no socket to Google, no real Chrome store, no real Keychain. Verified by construction (injected fakes / temp fixtures) and by the existing "no network in tests" rule.
5. **Docs match code.** Every concrete claim in `CLAUDE.md` and `README.md` about entrypoints, platforms, phases, and file existence is true against the code as it stands.
6. **Behavior preserved.** The only production code changes are H1 (browser fallback made cross-platform, `fire.py`), L2 (behavior-neutral constant wiring, `scaffold.py`), and M4 (a single docstring reword in `cookies.py:7`, zero behavior change). All pre-existing tests still pass unchanged. `cookies.py` macOS/Linux/Windows dispatch, `classify` rules, and `fire`'s single-shot structure are byte-for-byte preserved except where a fix is explicitly specified.
7. **No speculative deletion.** No symbol is removed unless proven dead and safe; the audit's two deletion candidates are dispositioned LEAVE (L1) and WIRE-IN (L2), not delete.

### Explicit non-goals

- No refactor of `fire.main()` or `WarmConnection` to add a connection-injection parameter (the module-attribute patch seam already works — see §5).
- No new dependency, no pytest, no network fixtures.
- No auto-refresh / RotateCookies work (separate, already-decided no-go).
- No git history rewrite (L7).

---

## 2. Finding disposition

| Finding | Audit sev | Disposition | Rationale |
|---|---|---|---|
| **C1** `fire.main()` send/classify wiring untested | critical | **MUST FIX** | Highest blast radius; the single-send guard is only asserted by inspection today. |
| **C2** `race._attempt()` untested | critical | **MUST FIX** | Deliberately multi-shot; an off-by-one here = duplicate POST. |
| **H1** `open_in_browser` macOS-only, ungated | high | **MUST FIX** | Actual bug: documented browser fallback silently never opens off-macOS. Cheap, aligns with the shipped cross-OS direction. |
| **H2** cookie decryption / header-assembly untested | high | **MUST FIX** | Wrong-account submission is a stated domain risk; success path + profile selection are untested. |
| **H3** `CLAUDE.md` — 5 false claims | high | **MUST FIX** | Actively misleads anyone (incl. future agents) before an edit. Docs-only, cheap. |
| **M1** test reads gitignored `config/answers.toml` | medium | **MUST FIX** | Required for success criterion 1 (green fresh checkout). |
| **M2** `fire.main()` cookie-preamble branches untested | medium | **SHOULD FIX** | Folds into the C1 test file at ~zero marginal cost; wrong exit code misdirects the operator. |
| **M3** `README.md` "four entrypoints" → six | medium | **SHOULD FIX** | Docs-only one-word fix. |
| **M4** `load()` described as "manual override only" | medium | **SHOULD FIX** | Docs-only; `load()`/`stored_header()` is now the supported stored-auth backend. |
| **M5** `classify.py:74` closed+LOAD_DATA branch untested | medium | **SHOULD FIX** | One cheap fixture; guards a real misfire path. |
| **L2** unused `TYPE_*` constants | low | **OPTIONAL / REVIEW** (resolved: wire in) | Not dead — `scaffold.py` re-encodes the same field-type ints. Wiring removes duplication, behavior-neutral. |
| **L4** `calibrate.py` `_one_sample` untested | low | **OPTIONAL / REVIEW** | Opt-in, `--yes`-gated measurement tool; affects accuracy not submission safety. Defer unless cheap. |
| **L3** `keychain_secret`/`open_in_browser` public-but-local | low | **OPTIONAL / REVIEW** | Cosmetic naming. `open_in_browser` is touched by H1 anyway; leave names as-is (no external importers, underscore buys nothing). |
| **L1** `Outcome.ALREADY_RESPONDED` unreachable | low | **INTENTIONALLY LEAVE UNCHANGED** | Wired into 4 non-test sites (`classify.py:45` def, `fire.py:39`, `race.py:85`, `calibrate.py:45`) + 2 tests; pre-wires a plausible future (Google response limits). Deleting trades safety margin for a metric the project doesn't value. Optional one-line clarifying comment only. |
| **L5** hardcoded macOS User-Agent | low | **INTENTIONALLY LEAVE UNCHANGED** | Cosmetic; Google Forms does not gate on UA. |
| **L6** `openssl`/`security` CLI runtime dependency | low | **INTENTIONALLY LEAVE UNCHANGED** | Deliberate (stdlib has no AES); documented. Monitor only. |
| **L7** real email in git author metadata | low | **INTENTIONALLY LEAVE UNCHANGED** | Historical; only remedy is history rewrite, not worth it. |

---

## 3. Implementation phases

Ordered to front-load risk reduction. Phases 1–3 touch **no production code** (tests only); Phase 4 is the single production **behavior** change; Phase 5 is docs plus one zero-behavior docstring reword (M4, `cookies.py:7`); Phase 6 is behavior-neutral. Each phase ends green.

- **Phase 1 — Green baseline (M1).** Make the fresh checkout pass. Must land first so later phases have a trustworthy regression signal.
- **Phase 2 — Critical safety tests (C1, C2, M2, M5).** New test coverage for the two POST paths and the folded-in cookie-preamble and classify branches. No production changes.
- **Phase 3 — Cookie assembly tests (H2 + keychain_secret).** New cookie tests. No production changes.
- **Phase 4 — Browser-fallback bug fix (H1).** The one production behavior change, plus its test.
- **Phase 5 — Documentation truth pass (H3, M3, M4).** Docs, plus M4's one-line docstring reword in `cookies.py:7` (zero behavior change).
- **Phase 6 — Optional wiring (L2), and L4 if cheap.** Behavior-neutral.

---

## 4. Per-fix specifications

### Phase 1 — M1: green fresh checkout

- **Current problem.** `tests/test_dryrun.py:67` calls `match.fill(spec, match.load_bank())` unpatched. `match.load_bank()` (`fastform/match.py:33-36`) defaults to `config/answers.toml`, which is gitignored (`.gitignore`). On a fresh checkout the file is absent → `FileNotFoundError`, suite reports 1 error. The test is also silently machine-dependent: on the author's box it passes only because a personal answer bank happens to exist.
- **Desired behavior.** The test drives `parse → match → compile → render` with a **literal, in-test answer bank** (a small `list[dict]` matching the f3 fixture's questions), never the real config. The assertions (`super-secret-value` redacted, `POST /forms/d/e/TESTID/formResponse` present) are unchanged.
- **Affected files.** `tests/test_dryrun.py` (only).
- **Tests that must exist afterward.** The existing `test_fixture_through_pipeline_is_redacted` still asserts the same two things, but from a literal bank. No reliance on `config/answers.toml` anywhere in the suite (grep confirms only this one call site among tests).
- **Acceptance criteria.** On a checkout with **no** `config/answers.toml`, `python3 -m unittest discover -s tests` is fully green. `grep -rn "load_bank()" tests/` returns nothing that reads the default path.
- **Constraints / regression risks.** The literal bank must actually match enough f3 questions that the pipeline produces a compiled body; but the assertions only require redaction + POST path, so even a minimal bank suffices. Do not change `match.load_bank`'s production default — the fix is test-side only.

### Phase 2 — C1: test the real `fire.main()` control flow

- **Current problem.** No test drives `fire.main()` through GET→parse→match→compile→**send**→classify (`fastform/fire.py:129-206`). The single-shot invariant (exactly one `conn.send` at `fire.py:183`, zero on every early return) — the sole guard against a duplicate row, per the module docstring `fire.py:1-8` — is asserted only by code inspection.
- **Desired behavior.** A new test class exercises every branch of `fire.main()` offline, asserting the **ordered sequence of connection calls** and the exit code for each, with the POST response routed through the **real** `classify()`.
- **Test seam (no production refactor).**
  - `unittest.mock.patch("fastform.fire.WarmConnection", return_value=fake)` — patches the name bound into fire's namespace at `fire.py:21`/constructed at `fire.py:130`. This is the repo's established pattern (`tests/test_cookies.py:59-61` patches `fastform.cookies.http.client.HTTPSConnection` identically).
  - `unittest.mock.patch("fastform.match.load_bank", return_value=LITERAL_BANK)` — patches the source module, so the same patch serves both `fire` and `race` tests.
  - `unittest.mock.patch("fastform.cookies.acquire_cookie_header", return_value="SID=test")`.
  - Invoke with `--no-browser` so no `open_in_browser` side effect.
- **`FakeConnection` contract.** Exposes `.calls` (an ordered `list[str]`), and:
  - `.connect()` → append `"connect"` (or raise `OSError` in the connect-failure case).
  - `.get(path, cookie)` → append `"get"`, return a `transport.Response` built from per-test bytes (a viewform fixture, or inline synthetic HTML), or raise `OSError`.
  - `.send(blob)` → append `"send"`, return a `transport.Response` built from a real `resp-*.bin` fixture, or raise `OSError`.
  - `.close()` → append `"close"`.
- **Cases and assertions.**

  | Case | GET body | POST response | Expected `.calls` | Exit code |
  |---|---|---|---|---|
  | Happy — recorded | f3 viewform | `resp-success.bin` | `["connect","get","send","close"]` | `OK` |
  | Happy — rejected | f3 viewform | `resp-rejected.bin` | `["connect","get","send","close"]` | `REJECTED` |
  | Happy — closed | f3 viewform | `resp-closed.bin` | `["connect","get","send","close"]` | `CLOSED` |
  | Signed out | inline `data-sign-in-to-continue="true"` HTML | — | `["connect","get","close"]` | `AUTH` |
  | Not parseable | inline garbage/closed body | — | `["connect","get","close"]` | `NOT_PARSEABLE` |
  | Blockers | viewform w/ a blocker-type question | — | `["connect","get","close"]` | `GAPS` |
  | Gaps, no `--force` | viewform w/ an unmatched required question + empty bank | — | `["connect","get","close"]` | `GAPS` |
  | MissingToken | inline `FB_PUBLIC_LOAD_DATA_` blob w/o `token`/`tag` | — | `["connect","get","close"]` | `NOT_PARSEABLE` |
  | connect OSError | — | — | `["connect","close"]` | `UNDETERMINED` |
  | get OSError | (raises) | — | `["connect","get","close"]` | `UNDETERMINED` |
  | **send OSError** | f3 viewform | (raises) | `["connect","get","send","close"]` | `UNDETERMINED` |

- **Why the ordered call-log, not a counter.** A bare `send_count == 1` proves count but not sequence; the log catches reordering (send before get) and a retry-shaped regression that a coincidental decrement could hide. The **send-OSError** row is the load-bearing one: it proves that when a send is issued but the reply is lost, `main()` returns `UNDETERMINED` and does **not** resend (`fire.py:196-204`). This is the test that goes red if anyone wraps `conn.send` in a retry loop.
- **Affected files.** `tests/test_fire.py` (extend). Fixtures already exist (`f3-viewform.html`, `resp-success.bin`, `resp-rejected.bin`, `resp-closed.bin`).
- **Acceptance criteria.** All rows pass; every non-happy row shows zero `"send"` entries except the send-OSError row (exactly one); happy rows show exactly one `"send"`. Removing `--no-browser` handling or introducing a second send breaks the suite.
- **Constraints / regression risks.** GET-side bodies use **inline synthetic bytes** (auth/garbage HTML has no captured fixture and needs none — precedent: `tests/test_classify.py:47-52`). POST-side uses **real `.bin` fixtures** through real `classify()` (CLAUDE.md: fixtures are ground truth; `resp-success.bin` is the exact case an earlier classifier got wrong). `MissingToken` is synthesized inline, no new committed fixture. Do not assert on `elapsed_ms` (nondeterministic).

### Phase 2 — C2: test the real `race._attempt()` control flow

- **Current problem.** `race._attempt()` (`fastform/race.py:133-163`) — the deliberately multi-shot GET-then-maybe-POST cycle — is called by no test. Only the pure decision tables (`race_loop`, `next_action`, `outcome_to_signal`) are covered, all via a **fake** `attempt()` supplied by the test. The real function that decides whether a POST goes out is unexercised.
- **Desired behavior.** A new test passes a `FakeConnection` **directly** as the `conn` argument (it is already a plain parameter — no monkeypatch needed) and asserts the returned `(attempted, Signal)` tuple **and** the call log for every branch.
- **Cases (complete enumeration of the return statements at `race.py:140,143,147,151,157,162,163`).**

  | Case | Condition | Expected return | Sends issued |
  |---|---|---|---|
  | GET fails | `conn.get` raises `OSError` | `(False, NOT_OPEN)` | 0 |
  | Signed out | body has sign-in marker | `(False, AUTH)` | 0 |
  | Not parseable | `parse.NotParseable` | `(False, NOT_OPEN)` | 0 |
  | Blocked | blockers or gaps-without-force | `(False, BLOCKED)` | 0 |
  | Not ready | `compile.MissingToken` | `(False, NOT_OPEN)` | 0 |
  | Send times out | `conn.send` raises `OSError` | `(True, UNKNOWN)` | 1 (attempted) |
  | Send lands | `conn.send` returns success `.bin` | `(True, RECORDED)` | 1 |

- **Affected files.** `tests/test_race.py` (extend), reusing `LITERAL_BANK` and the same `FakeConnection` shape as C1 (share via a small test helper module or duplicate minimally — do not refactor production code to share it).
- **Acceptance criteria.** Every non-send row asserts `"send"` never appears in the call log (this is the multi-shot safety property: no POST on auth/closed/blocked/not-ready). The two send rows assert exactly one `"send"`.
- **Constraints / regression risks.** Use **one** representative for the send-lands row (`RECORDED`); the full `Outcome → Signal` mapping is already exhaustively tested at `tests/test_race.py:29-45` — do not duplicate it here.

### Phase 2 — M2: `fire.main()` cookie-preamble branches (fold into C1 file)

- **Current problem.** Only `StoredCredentialMissing` and `AuthExpired` are tested at the `fire.main()` level (`tests/test_fire.py:61-79`). `NoProfile` (`fire.py:104-112`, which also calls `resolve_accounts()` and has a nested `except`), `LiveUnsupported` (`fire.py:116-118`), and generic `ChromeCookieError` (`fire.py:122-124`) are untested.
- **Desired behavior.** Add three cases patching `fastform.cookies.acquire_cookie_header` to raise each exception; assert the exit code (`CONFIG` for NoProfile/LiveUnsupported/ChromeCookieError) and that no connection is constructed (the preamble returns before `WarmConnection`). For `NoProfile`, also patch `cookies.resolve_accounts` to return a small list and assert the account listing prints.
- **Affected files.** `tests/test_fire.py`.
- **Acceptance criteria.** Each exception maps to its documented exit code; `WarmConnection` is never constructed on these paths (assert the patch's `call_count == 0`).
- **Constraints.** Pure additive test; no production change.

### Phase 2 — M5: `classify.py:74` closed-with-LOAD_DATA branch

- **Current problem.** `classify()` at `fastform/classify.py:74` returns `CLOSED` only when `CLOSED_MARKER in body and LOAD_DATA not in body`. The case where a page mentions `closedform` **but still carries** `FB_PUBLIC_LOAD_DATA_` (must NOT be classified CLOSED) has no explicit test.
- **Desired behavior.** A test feeds a synthetic body containing both `closedform` and `FB_PUBLIC_LOAD_DATA_` (and a form element) and asserts the outcome is **not** `CLOSED` (it should fall through to REJECTED via the form-element rule).
- **Affected files.** `tests/test_classify.py`.
- **Acceptance criteria.** The new assertion passes; the existing closed-page test (real `resp-closed.bin`) still passes.
- **Constraints.** Synthetic inline body is acceptable here (this is a structural boundary case, not a captured-response claim). No production change.

### Phase 3 — H2: cookie header assembly + profile selection

- **Current problem.** The path profile-selection → decryption → Cookie-header assembly has no success-path test. `_decrypt_profile`'s `setdefault` first-wins dedup (`fastform/cookies.py:277`) and the empty-jar raise (`:278-279`) are untested. Wrong-account/garbled-header submission is the domain risk.
- **Key design correction (from challenge review).** Test through the **public** `cookie_header_from_chrome(profile, cfg)` (`cookies.py:283-308`), **not** the internal `_decrypt_profile`. Reason: `_decrypt_profile` never reads `cfg.chrome_root` (it reads `chosen.path / "Cookies"`, `cookies.py:274`); `chrome_root` is consumed only by `list_profiles(cfg.chrome_root)` inside the public function (`cookies.py:301`). Testing the internal cannot exercise profile selection at all — which is exactly the wrong-account risk.
- **Desired behavior / tests.**
  1. **Wrong-account canary (real openssl, primary test).** Build **two** temp profile dirs under one `chrome_root`, reusing the established patterns (`tests/test_cookies.py:136-142` `_encrypt` via real local `openssl`, `:162-173` `_profile_dir` temp sqlite). Profile A holds `SID=alice-value` (plus a duplicate-name pair to exercise dedup); Profile B holds `SID=bob-value` (plus its own duplicate-name pair). Construct `LiveConfig(chrome_root=root, iterations=<matching iters>, secret_fn=lambda: "known-secret")`. Call `cookie_header_from_chrome("Profile B", cfg)`. Assert: (i) the header equals the expected set built from Profile B's **first-inserted** value per name (proves `setdefault`); (ii) the header **contains** `bob-value` and **does not contain** `alice-value` (the canary — fails if selection reads the wrong directory or ignores the profile filter).
  2. **Empty-jar guard (internal, self-contained).** Call `_decrypt_profile` directly with a synthetic `ChromeProfile` whose DB has only undecryptable/non-Google rows → assert `ChromeCookieError` (`cookies.py:278-279`). Selection is irrelevant here, so the internal call is appropriate.
  3. **Jar-assembly edge cases (stubbed, no openssl).** `patch("fastform.cookies.decrypt_value", side_effect=...)` over a synthetic profile with many duplicate names and interleaved `None` returns; call `_decrypt_profile` directly; assert first-wins/`None`-skip/join behavior exhaustively without N subprocess forks. (The cipher itself is already fully covered by `TestDecryptValue`/`TestDecryptDomainHashPrefix` — do not re-prove it.)
- **`keychain_secret` failure (separate class, NOT part of H2 scope).** `TestKeychainSecret`: `patch("fastform.cookies.subprocess.run", ...)` returning `returncode=1` → assert `ChromeCookieError` (`cookies.py:192-195`). Note it fails loud/closed **before** any decryption — it cannot cause a wrong-account header, so it does not close H2; it's added because the audit requested it and it's ~4 lines.
- **Affected files.** `tests/test_cookies.py` (extend).
- **Acceptance criteria.** The canary test fails if `cookie_header_from_chrome` is altered to read `profiles[0]` or ignore the name; the empty-jar and dedup tests pass; `TestKeychainSecret` passes. No real Chrome store, Keychain, or network touched — temp sqlite + local openssl only (the openssl dependency already exists in this test module).
- **Constraints / regression risks.** The encryption in the canary test must use the same `iterations` the `LiveConfig` declares, or decryption silently yields garbage (caught by the value assertions, but note it). Profile B must be selected by **name**, not by cookie count ordering — give the two profiles cookie counts that would order A first, so the test also proves name-match beats ordering.

### Phase 4 — H1: cross-platform browser fallback

- **Current problem.** `open_in_browser` (`fastform/fire.py:65-72`) shells `["open", url]` — a macOS-only binary — with no platform gate. On Linux/Windows this raises `FileNotFoundError`, swallowed by `except OSError: pass` (`fire.py:71-72`), so the documented fallback silently never opens.
- **Desired behavior.** Select the launcher by platform: macOS → `open`, Linux → `xdg-open`, Windows → `os.startfile` (or `["cmd", "/c", "start", "", url]`). Preserve the existing "costs nothing if unused, never raises" contract — a missing launcher still degrades silently. macOS behavior is **unchanged** (still `open`).
- **Affected files.** `fastform/fire.py` (`open_in_browser` only). `tests/test_fire.py` (new test).
- **Tests that must exist afterward.** A test patching `fastform.fire.sys.platform` (or an injected platform arg) + `fastform.fire.subprocess.Popen` asserting the correct argv per platform (`open`/`xdg-open`) and that a `FileNotFoundError` from `Popen` is still swallowed (returns `None`, no raise). If `os.startfile` is used for Windows, guard the test with the appropriate skip or patch since the attribute exists only on Windows.
- **Acceptance criteria.** macOS argv is still `["open", url]`; Linux argv is `["xdg-open", url]`; the swallow-on-missing contract holds on every platform; `fire.main()` happy-path tests (which pass `--no-browser`) are unaffected.
- **Constraints / regression risks.** This is the **only** production behavior change in the spec. Keep the smallest possible dispatch (a 3-branch `if`), no new module, no abstraction. Do not change the call site (`fire.py:126-127`) or the `--no-browser` flag. `os.startfile` is Windows-only — reference it via `getattr(os, "startfile", None)` or a platform branch that Python never evaluates off-Windows, so the module still imports everywhere.

### Phase 5 — H3, M3, M4: documentation truth pass

- **H3 — `CLAUDE.md` (5 false claims).**
  - **Current problem / desired behavior**, each a factual correction:
    1. `CLAUDE.md:55-56` "`tools/dryrun.py` … was never built" → it exists (`tools/dryrun.py:1-156`) with `tests/test_dryrun.py`. Remove the false note.
    2. `CLAUDE.md:48,56` "the only entrypoint" → there are 7 runnable entrypoints (`fire.py`, `race.py:267`, `tools/dryrun.py:154`, `tools/calibrate.py:166`, `tools/probe.py:224`, `tools/scaffold.py:229`, `tools/auth-check.py:20`). List them or point to README's Status section.
    3. `CLAUDE.md:63-65` "only Phases 0–4 are built" → race (Phase 6-flavored), calibrate (Phase 5), probe, scaffold shipped. Correct the phase-completion claim to match `README.md:250-265`.
    4. `CLAUDE.md:29,32-36` "macOS only" → macOS/Linux live-read + any-OS stored auth (`cookies.py:147-179`). Correct the platform claim.
    5. `CLAUDE.md:70,80,85` "wired together only in `fire.py`" / "the ONLY place touching network + domain" → `race.py` is a second orchestrator that also decides to send. Correct the architecture section and add `race.py`/`resolve.py` to the pipeline diagram (`CLAUDE.md:73-81`).
  - **Affected files.** `CLAUDE.md`.
  - **Acceptance criteria.** Every corrected claim is verifiable against the code; no remaining statement in `CLAUDE.md` contradicts a file/flag/entrypoint that exists.
- **M3 — `README.md:260`** "resolved automatically across all four entrypoints" → six (`resolve.resolve_and_report` is called from `fire.py:88`, `race.py:191`, `dryrun.py:61`, `probe.py:169`, `calibrate.py:110`, `scaffold.py:159`). Change "four" → "six" (or "every entrypoint").
- **M4 — `cookies.py:7` docstring + `CLAUDE.md:98`** describe `load()` as a manual override only. Reword to state `load()`/`stored_header()` is the supported **stored** auth backend (the Windows default and documented portable path), not merely a fallback.
- **Constraints.** H3 and M3 are docs-only (`CLAUDE.md`, `README.md`). M4 touches one production file — the `cookies.py:7` module docstring — but changes **no** executable code and **no** behavior; it is the sole `.py` edit in this phase and must show only a docstring change in the diff. Keep all corrections factual and minimal; do not rewrite sections that are already correct.

### Phase 6 — L2 (wire in), L4 (optional)

- **L2 — wire the field-type constants.**
  - **Current problem.** `TYPE_PARAGRAPH`/`TYPE_LINEAR_SCALE`/`TYPE_DATE`/`TYPE_TIME` (`fastform/parse.py:14,18,21,22`) are unreferenced by name, while `tools/scaffold.py:23-26`'s `TYPE_LABELS` re-encodes the same 11 field-type integers as raw literals — one half-finished refactor, not four dead constants.
  - **Desired behavior.** In `tools/scaffold.py`, extend the `from fastform.parse import …` (currently `scaffold.py:20`, imports `TYPE_SECTION`) to import all 11 named type constants, and rewrite `TYPE_LABELS` to key on those names instead of raw ints. `type_label()` output is **identical**.
  - **Affected files.** `tools/scaffold.py`.
  - **Tests that must exist afterward.** The existing `tests/test_scaffold.py` label/output tests must pass **unchanged** (proves behavior-neutral). No new test required unless a label mapping lacks coverage.
  - **Acceptance criteria.** `grep` shows the four constants now referenced; `scaffold.py` contains no raw field-type integer literals in `TYPE_LABELS`; `test_scaffold.py` green.
  - **Constraints / regression risks.** Behavior must not change — this is purely replacing magic numbers with the canonical names. Verify each name→int mapping matches the previous literal exactly before committing.
- **L4 — `calibrate.py` `_one_sample` (optional).** If time permits, add a test injecting a fake connection to `_one_sample` (`tools/calibrate.py:71-81`) mirroring the C1 `FakeConnection`. Low priority: opt-in `--yes`-gated tool, measurement accuracy not submission safety. May be deferred without affecting success criteria.

---

## 5. C1/C2 test strategy — how we test the real POST flow without submitting

This section consolidates the duplicate-submission-safety strategy required by the brief.

**The seam.** `fire.main()` constructs `WarmConnection(parts.netloc)` by looking up the name bound into its own module at import (`fire.py:21`). `unittest.mock.patch("fastform.fire.WarmConnection", return_value=fake)` intercepts construction with **no production change** — the same technique the suite already uses for `HTTPSConnection` (`test_cookies.py:59-61`). `race._attempt()` needs no patch at all: `conn` is a plain parameter (`race.py:133`), so the test passes a `FakeConnection` directly. Adding a connection-injection parameter to `fire.main()` would be a refactor solely for testability and is explicitly rejected — the module-attribute seam already works.

**No real submission — three independent guarantees.**
1. The connection is a hand-written `FakeConnection`; there is no socket. `.send()` returns bytes from a committed `resp-*.bin` fixture or raises — it never reaches the network.
2. `fastform.match.load_bank` is patched to a literal bank (also the M1 fix), so no config file is read; `cookies.acquire_cookie_header` is patched to a constant, so no Chrome store or Keychain is touched.
3. Tests pass `--no-browser`, so no `open`/`xdg-open` subprocess spawns.

**How duplicate protection is proven.** `FakeConnection` records an **ordered call log**. The happy path must be exactly `["connect","get","send","close"]` — one send. Every pre-send early-return branch must be `["connect","get","close"]` — **zero** sends. The load-bearing test is **send-OSError**: `.send()` raises, the log is `["connect","get","send","close"]` (the send was issued exactly once), and `main()` returns `UNDETERMINED` — proving that a lost-reply send is **not** retried (`fire.py:196-204`). If a future change wraps `conn.send` in a retry loop, the log grows a second `"send"` and this test fails. This is strictly stronger than a send counter: it catches reordering and coincidental count-preserving bugs. The same ordered-log assertion covers `race._attempt()`, where every non-send branch must show no `"send"` — the multi-shot module's guarantee that it does not POST on auth/closed/blocked/not-ready.

**Real fixtures through real classify.** The POST response is decoded by the **unmocked** `classify()` from real `resp-success.bin`/`resp-rejected.bin`/`resp-closed.bin`. This makes the `fire.main()` tests a second consumer of the classifier, so a future classify regression (the exact class of bug that once reported a recorded submission as REJECTED) fails here too. GET-side auth/garbage bodies use inline synthetic bytes (no captured equivalent exists or is needed).

---

## 6. Validation strategy and expected final test state

**Per phase.** Run the full suite after each phase: `python3 -m unittest discover -s tests -v`. Phases 1–3, 5, 6 must not change any existing assertion's result. Phase 4 changes only `open_in_browser` and adds its own test.

**Regression guard for "behavior preserved."** Before Phase 4, run the suite and record the pass set. After Phase 4, the same set passes plus the new browser test; no pre-existing test changes outcome. `classify.py`, `parse.py`, `match.py`, `compile.py`, `transport.py`, and `fire.main()`'s control flow (other than `open_in_browser`) are untouched; `cookies.py`'s executable code is untouched (M4 edits only its module docstring). Confirm via `git diff` that production changes are limited to `fastform/fire.py` (H1, behavior), `tools/scaffold.py` (L2, behavior-neutral), and `fastform/cookies.py` (M4, docstring only — the diff there must contain no executable-line change).

**Cross-checkout check for M1.** Temporarily move `config/answers.toml` aside (or test in a fresh clone) and confirm the suite is green — the condition that fails today.

**No-network / no-secret audit of new tests.** Grep the new tests for any real host, `CHROME_ROOT`, real Keychain call, or `config/` default path. All connections must be fakes or `127.0.0.1`; all cookie material must be temp-encrypted test values.

**Expected final state.**
- Today: 218 tests, **1 error** (M1).
- After: 218 existing (all green) **+ ~25 new** tests (C1 ~11, C2 7, M2 3, M5 1, H2 3 + keychain 1) — exact count not prescribed — **0 failures, 0 errors**, on a fresh checkout with no local config. New production code confined to two files; behavior changed only for the cross-platform browser fallback.

---

## 7. Final checklist — every finding to its disposition

| # | Finding | Disposition | Phase | Production change? |
|---|---|---|---|---|
| C1 | `fire.main()` send/classify untested | MUST FIX — add tests | 2 | No |
| C2 | `race._attempt()` untested | MUST FIX — add tests | 2 | No |
| H1 | `open_in_browser` macOS-only | MUST FIX — gate by platform | 4 | **Yes** (`fire.py`) |
| H2 | cookie header assembly untested | MUST FIX — add tests (via public fn + canary) | 3 | No |
| H3 | `CLAUDE.md` 5 false claims | MUST FIX — correct docs | 5 | No |
| M1 | test reads gitignored `answers.toml` | MUST FIX — literal bank in test | 1 | No |
| M2 | `fire.main()` preamble branches untested | SHOULD FIX — fold into C1 file | 2 | No |
| M3 | README "four entrypoints" | SHOULD FIX — → six | 5 | No |
| M4 | `load()` "manual override only" | SHOULD FIX — reword | 5 | Docstring only (`cookies.py:7`), zero behavior |
| M5 | `classify.py:74` branch untested | SHOULD FIX — add fixture test | 2 | No |
| L2 | unused `TYPE_*` constants | OPTIONAL → WIRE IN (scaffold) | 6 | Yes (behavior-neutral, `scaffold.py`) |
| L4 | `calibrate._one_sample` untested | OPTIONAL / REVIEW — defer unless cheap | 6 | No |
| L3 | public-but-local names | OPTIONAL / REVIEW — leave names as-is | — | No |
| L1 | `ALREADY_RESPONDED` unreachable | INTENTIONALLY LEAVE — optional comment | — | No |
| L5 | hardcoded macOS User-Agent | INTENTIONALLY LEAVE | — | No |
| L6 | `openssl`/`security` runtime dep | INTENTIONALLY LEAVE — monitor | — | No |
| L7 | email in git author metadata | INTENTIONALLY LEAVE | — | No |

**Every audit finding is accounted for:** 6 MUST FIX, 4 SHOULD FIX, 3 OPTIONAL/REVIEW, 4 INTENTIONALLY LEAVE UNCHANGED.
