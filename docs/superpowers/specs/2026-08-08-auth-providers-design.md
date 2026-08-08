# Auth cookie providers — cross-OS design

**Date:** 2026-08-08
**Status:** design, pending review

## Problem

`cookies.py` today reads Chrome's live cookie store on **macOS only**: it shells
`security find-generic-password` for the Keychain secret, hardcodes the macOS
Chrome path, and uses macOS's PBKDF2 iteration count (1003). This ties the tool
to one OS and one machine's Chrome profile folder. Two things are wanted:

1. **Run on Linux and Windows**, not just macOS.
2. **A portable credential** that works on any machine / CI with no local Chrome
   at run time.

Constraint that shapes everything (measured, unchanged): there is **no official
API to submit a Forms response**, so a real browser session cookie is required;
and `__Secure-1PSIDTS` rotates every few minutes, so a captured header dies in
~20 min unless refreshed.

## Two backends behind one interface

Introduce one entry point the callers use for auth:

```
acquire_cookie_header(profile: str | None) -> str   # freshest header, or raises
```

It reads `[auth] method`, selects the backend, and returns the header. **What
changes in the callers, and what does not:** the *pipeline* (parse → match →
compile → send → classify) is untouched. Only each caller's **auth preamble**
changes — the block that today is `profile = args.profile or load_profile();
if not profile: list accounts; exit 7` becomes a call to
`acquire_cookie_header(args.profile)` wrapped in a try/except that maps its
errors to the existing exit codes (see Selection). This is a real, small change
in `fire`, `race`, `scaffold`, `dryrun`, `calibrate` — not "no change."

Errors it raises (all already mapped to exit codes by callers today):
- `NoProfile` — live method, no profile set → caller lists Chrome accounts, exit
  `CONFIG` (7). This is the live-only "which account?" path.
- `StoredCredentialMissing` — stored method, no/empty `config/cookies.txt` →
  caller prints paste instructions, exit `CONFIG` (7).
- `ChromeCookieError` — decrypt/read failure → exit `CONFIG` (7).
- `AuthExpired` — stored header no longer authenticates → exit `AUTH` (4).

### Backend A — "live" (macOS + Linux)

Reads and decrypts Chrome's store at call time. Stores nothing. This is today's
code, generalized:

| | macOS (today) | Linux (new) |
|---|---|---|
| Chrome root | `~/Library/Application Support/Google/Chrome` | `~/.config/google-chrome` |
| PBKDF2 iterations | 1003 | 1 |
| Secret source | Keychain (`security ...`) | Secret Service (`secret-tool lookup ...`), fallback password `"peanuts"` for `v10` |
| Cipher | AES-128-CBC via `openssl` | same |
| Salt / IV / keylen | `saltysalt` / 16×`0x20` / 16 | same |

The platform default on macOS/Linux. **Not available on Windows** (Chrome there
uses AES-256-GCM with app-bound encryption — no stdlib/openssl-CLI decrypt path);
Windows defaults to the stored backend, and *explicitly* setting `method = "live"`
there raises a clear error pointing at the stored backend.

### Backend B — "stored + refresh" (all OSes)

Reads a Cookie header the user pasted once into `config/cookies.txt`
(already gitignored; already has `cookies.load()`), then refreshes the volatile
`__Secure-1PSIDTS` before returning it:

1. `load()` the stored header.
2. **Refresh:** POST the stored cookies to `https://accounts.google.com/RotateCookies`;
   read the fresh rotating token(s) from the `Set-Cookie` response; splice them
   into the header, replacing the stale value(s). The Task 0 spike confirms
   *which* tokens rotate — `__Secure-1PSIDTS` for certain, and possibly
   `__Secure-3PSIDTS`; the splice replaces every rotating cookie the response
   returns, not a hardcoded single name.
3. Return the spliced header.

If refresh fails or the stored `__Secure-1PSID` has expired (sign-out, password
change, age-out): raise `AUTH: stored credential expired — re-capture from
DevTools` (exit 4).

**Degraded mode (if the Task 0 spike shows RotateCookies does not work for Forms
auth):** Backend B ships as *paste-only* — it returns the stored header
unchanged, valid ~20 min. Still usable for fire-now; the refresh step is simply
omitted and documented as such. The feature is not blocked on the spike.

## OS matrix

| OS | live-read (A) | stored + refresh (B) |
|---|---|---|
| macOS | ✅ default | ✅ |
| Linux | ✅ default | ✅ |
| Windows | ❌ | ✅ (only option) |

## Selection

A new `[auth] method` key in `config/profile.toml`:

- **unset → platform default:** `live` on macOS/Linux (zero setup); **`stored`
  on Windows** (live-read is impossible there, so there is nothing to fall back
  from — a Windows user just pastes `config/cookies.txt`, no `profile.toml` edit).
- `method = "stored"` → Backend B on any OS.
- `method = "live"` set **explicitly** on Windows → raises `LiveUnsupported`
  (the user forced an impossible mode; the error names `method = "stored"`).

This means a Windows user edits **one** file (`cookies.txt`), not two — the
redundant "set method *and* paste" step is removed.

**Profile gate by method** — the CLAUDE.md invariant "the profile is required,
the tool refuses to guess" holds *only for live*, where a machine can have
several profiles on different accounts:

- **live:** `--profile`/`load_profile()` is required; unset → `NoProfile` → list
  accounts, exit 7 (today's behaviour, now raised from `acquire_cookie_header`).
- **stored:** the pasted header already fixes one identity, so **no profile is
  needed and `--profile` is ignored**. The gate does not fire. Identity is
  confirmed once at setup via `auth-check`, which prints the resolved account.

### `resolve_accounts` under each method

`resolve_accounts()` enumerates Chrome profiles and pairs each with its account —
inherently a **live-only** operation (it reads the local store). Behaviour:

- **live (macOS/Linux):** unchanged — one `(ChromeProfile, email)` per profile.
- **stored / Windows:** there are no readable local profiles. `resolve_accounts`
  returns `[]`. The stored backend instead exposes `verify_stored() ->
  (signed_in, email)` (a single `verify()` of the pasted header), which is what
  `auth-check` and the caller's "no profile" message use in stored mode. Callers
  that today print the profile list must, in stored mode, print the stored
  identity (or the paste-setup hint if the file is missing) instead.

## Capture UX

- **Live (macOS/Linux):** no manual step — reads the DB directly, as today.
- **Stored (any OS):** one-time manual paste — DevTools → Network → copy a
  `docs.google.com` request's `Cookie:` header → paste into `config/cookies.txt`
  → run `python3 tools/auth-check.py` once to confirm it authenticates and print
  the account. Works on Windows because DevTools shows decrypted values
  regardless of app-bound encryption.

**Non-goal:** auto-launching Chrome with `--remote-debugging-port` to scrape
cookies via CDP. It needs a WebSocket client (absent from stdlib), must
close+relaunch the user's Chrome against the profile lock, and re-adds the
browser dependency the stored backend exists to remove. A 30-second paste once
every few months is preferable. Revisit only if requested.

## Git hygiene (explicit)

### What counts as a credential (must NEVER be on git)

A **credential** here is anything that authenticates as the user or is specific
to their machine. Committing any of these leaks account access or breaks other
users' setups:

- **`config/cookies.txt` — the highest-severity secret.** The stored Cookie
  header contains `__Secure-1PSID`, the SAPISID family, and related session
  cookies. Together they are **full Google account access** — anyone with this
  file can act as the user across all of Google, not just Forms. Treat it like a
  password. Never commit it, never paste it into an issue/PR/log, never send it
  to an external service.
- **`config/profile.toml`** — the Chrome profile name and `[auth] method` are
  machine-specific; committing them makes the tool submit as the wrong profile
  (or fail) on someone else's machine.
- **`config/answers.toml`** — the user's real submitted answers (name, email,
  phone). Personal data, not a session secret, but still must not ship.

The live-read backend (macOS/Linux) stores **no** credential at all — it decrypts
Chrome's store in memory at call time and keeps nothing. Only the **stored**
backend writes a credential to disk (`config/cookies.txt`), which is exactly why
that file must be gitignored and is the one to guard hardest.

### Enforcement

**Never committed — gitignore, ship a `.example` instead:**

| File | Holds | Severity | Action |
|---|---|---|---|
| `config/cookies.txt` | stored header = **full-account cookies** | **critical (account access)** | already gitignored ✅; add `config/cookies.txt.example` (paste instructions, no real cookies) |
| `config/profile.toml` | profile name + `[auth] method` | machine-specific | already gitignored ✅; update `.example` to show commented `[auth] method` |
| `config/answers.toml` | personal answers (PII) | personal data | **currently tracked** — `git rm --cached`, gitignore, and commit the current generic copy as `config/answers.toml.example` |

Concrete `.gitignore` state after this work (the first two lines already exist;
add the third):

```gitignore
config/cookies.txt
config/profile.toml
config/answers.toml
```

**Committed — safe (templates only):** `config/cookies.txt.example`,
`config/profile.toml.example`, `config/answers.toml.example`, and `.gitignore`.
No user-specific or secret value ever ships. A fresh clone has only templates;
the tool prompts for setup when a real file is missing (existing safe path —
profile unset → list accounts / stored file missing → clear message).

The plan's git-hygiene task MUST verify with `git ls-files config/` that no real
credential file is tracked before it is considered done.

## Structure for testability

`cookies.py` splits by responsibility, keeping the public names stable:

- `_live_config(platform) -> LiveConfig` — per-OS Chrome root, PBKDF2 iteration
  count, and secret source (Keychain on macOS, `secret-tool`/`peanuts` on Linux);
  raises `LiveUnsupported` on Windows. Feeds the shared `derive_key` /
  `decrypt_value` / `_read_cookies`.
- `stored_header()` + `refresh_psidts(header) -> str` — the stored backend; the
  network call in `refresh_psidts` is behind an injected `connection_factory`,
  like `resolve.py`.
- `acquire_cookie_header(profile)` — the single entry callers use. It resolves
  the method (explicit `[auth] method`, else the platform default: `stored` on
  Windows, `live` elsewhere), dispatches to the live or stored backend, and
  raises the typed errors listed above. Dispatch is inline here — there is no
  separate `select_backend` object (YAGNI); `_live_config` raising is what
  enforces "no live on Windows."
- `cookie_header_from_chrome(profile)` stays as the **live** backend's own
  method (unchanged signature and behaviour); `resolve_accounts` stays live-only
  and returns `[]` under stored/Windows; the stored backend adds
  `verify_stored()`. Callers switch from calling `cookie_header_from_chrome`
  directly to calling `acquire_cookie_header`.

**Minor / deferred:** `USER_AGENT` (`cookies.py:20`) is a macOS Chrome string,
sent on every request regardless of OS. Google does not require the UA to match
the OS for this POST, so it is left as-is; making it per-OS is out of scope and
noted only so the inconsistency is a known choice, not an oversight.

## Testing (all offline)

- `acquire_cookie_header` dispatch: macOS/Linux unset → live (no profile →
  `NoProfile`); `"stored"` → stored (ignores profile); Windows unset → stored;
  Windows + explicit `"live"` → raises `LiveUnsupported` naming `method = "stored"`.
- Linux live constants: `derive_key` with iterations=1 against a known vector;
  `decrypt_value` round-trip through local `openssl` (as the macOS test does).
- `refresh_psidts`: injected fake connection returns a `Set-Cookie` with a new
  `__Secure-1PSIDTS`; assert it replaces the stale value and leaves other
  cookies intact. A refresh failure → the documented AUTH error.
- Degraded mode: stored backend with refresh disabled returns the header
  verbatim.
- No network, no real Chrome, no real Keychain/Secret Service — the secret
  source is injected for the backend tests.

**Cannot be tested offline (needs a real environment), called out honestly:**
- Linux constants against a *real* Linux Chrome store (spike, once).
- `RotateCookies` actually returning a Forms-valid `__Secure-1PSIDTS` (Task 0).

## Tasks (authoritative breakdown lives in the plan)

This is a rough map; the ordered, TDD task list is in
`docs/superpowers/plans/2026-08-08-auth-providers.md`.

- **RotateCookies spike (gating for refresh only).** Prove refresh returns a
  working rotating token for a Forms POST. Go → build refresh. No-go → the stored
  backend ships paste-only. Everything else builds regardless.
- Provider seam: `_live_config` + `acquire_cookie_header` + typed errors (pure,
  tested); macOS live backend refactored under it with behaviour preserved (all
  current cookie tests still pass).
- Linux live backend (constants + `secret-tool`/`peanuts`).
- Stored backend: `stored_header` + `verify_stored`, and `refresh_psidts` wired
  into the acquire stored branch (or paste-only per the spike).
- `[auth] method` config + Windows explicit-live error + the **caller auth
  preamble** change in `fire`/`race`/`scaffold`/`dryrun`/`calibrate` (swap the
  profile gate for `acquire_cookie_header`, branch the "no auth" message by
  method). Verify each caller's exit codes are unchanged for the live path.
- Task 5 — `tools/auth-check.py` (uses `verify_stored`).
- Task 6 — git hygiene: gitignore/untrack `answers.toml`, add `.example`
  templates; README (OS matrix + both capture flows).

## Success criteria

- macOS behaviour is unchanged (all current cookie tests still pass).
- Linux: live-read builds a valid header from a real Linux Chrome (verified once
  by hand).
- Any OS incl. Windows: with a pasted `config/cookies.txt`, the tool fires
  without reading a local Chrome store.
- Windows + live-read → clear error naming `method = "stored"`.
- No secret or per-user file is tracked; a fresh clone carries only templates.
- `fastform/` remains stdlib-only.
