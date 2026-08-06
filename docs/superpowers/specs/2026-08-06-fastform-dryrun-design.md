# fastform dry-run tool — design

**Date:** 2026-08-06
**Status:** approved (design), pending implementation plan
**Scope:** one new file, `tools/dryrun.py`. No changes to `fastform/`.

## Goal

Give the operator a way to run the entire fastform pipeline **except the send**,
and see exactly what a real `fire` would POST — so they can confirm their
answers match the form and the request builds, before it counts.

The README (rewritten 2026-08-06) already promises this command:

```bash
python3 tools/dryrun.py --url <viewform-url>
```

This spec closes the gap between that promise and the code.

## Why it exists

`fire` is single-shot and irreversible: there is no server-side duplicate
protection, so every accepted POST appends a row. That makes a *look before you
fire* step valuable — but the value is entirely in the pre-send stages (does the
profile resolve, is the session live, do answers match questions, does the
request compile), none of which require actually sending. `dryrun` runs those
stages and stops.

## What it does NOT do

- It does **not** send. There is exactly one place in the codebase that calls
  `conn.send`, and that is `fire.py`. This tool never sends, retries, or writes.
- It does **not** modify `fastform/`. `fire.py` in particular is left untouched.
- It does **not** print the live `Cookie` header value (see Safety).

## Flow

`dryrun` mirrors `fire`'s pre-send sequence exactly, stage for stage, so its
verdict reflects what `fire` would actually do:

1. Parse args: `--url` (required), `--profile` (override config), `--force`
   (same meaning as `fire`: proceed past unmatched required questions).
2. Resolve the Chrome profile (`--profile` or `config/profile.toml`). If unset,
   list available accounts and exit **7** — identical to `fire`.
3. Read **live** cookies via `cookies.cookie_header_from_chrome(profile)`. On
   `ChromeCookieError`, exit **7**.
4. Warm GET of the form via `transport.WarmConnection` (`connect()` → `get()` →
   `close()`). Dry-run has no latency budget, so it does not keep the connection
   warm for a send the way `fire` does — it just needs the page once.
5. Sign-in check **before** parsing: `parse.requires_sign_in(body)`. If signed
   out, exit **4**. (A sign-in-required form serves HTTP 200 with full structure
   while signed out, so parsing alone proves nothing about auth.)
6. `parse.parse(body, url)` → `FormSpec`. On `NotParseable`, exit **2**.
7. `match.fill(spec, match.load_bank())` → `FilledForm`. Report blockers and
   gaps. With blockers, or with gaps and no `--force`, exit **6**.
8. `compile.build(spec, filled, cookie, email=...)` → `RequestBlob`. On
   `MissingToken`, exit **2**.
9. Print the preview (below) and exit **0**.

## Output

A readable report, not raw wire bytes. `FormSpec` carries no form-level title,
so the header keys on the form id and the question counts:

```
form       <form_id>
account    you@example.com
questions  8 total · 7 matched · 0 gaps · 0 blockers · confidence 0.95

POST /forms/d/e/<form_id>/formResponse
  Cookie: <live session — 14 cookies, hidden>
  Content-Type: application/x-www-form-urlencoded
  Content-Length: 312
  User-Agent: ...
  Referer: ...
  Origin: https://docs.google.com

body (312 bytes):
  entry.123=Your+Name&entry.456=...&token=...&tag=...&fvv=1&fbzx=...
```

- When blockers or gaps are present, they are listed by `entry_id`/type and
  text, the same way `fire` prints them, before the tool exits non-zero.
- `account` shows `parse.signed_in_email(body)`, or `(none detected)`.

## Safety: the Cookie header is the only redaction

`RequestBlob.headers["Cookie"]` is the live Google session — the one true secret
in the request. Printing it to a terminal writes it into scrollback, shell
history-adjacent logs, and any captured output. So `dryrun` replaces **only**
that value with `<live session — N cookies, hidden>`, where `N` is the count of
`;`-separated pairs in the header.

Everything else in the request is safe to print in full:

- `token` and `tag` are per-page-load values that expire in minutes and are
  worthless once the page they came from is gone.
- `fbzx`, `fvv`, `pageHistory`, `submissionTimestamp` are non-secret.
- The `entry.*` answers are the operator's own submitted values.

## Structure and dependencies

- **Self-contained orchestration.** `dryrun.py` imports the pipeline *modules*
  (`cookies`, `parse`, `match`, `compile`, `transport`) and sequences them
  itself. It does not reuse `fire.py`'s orchestration, and it does not modify
  `fire.py`. The real logic lives in the shared modules; only the short
  stage-ordering is echoed, and if it ever drifts from `fire`, the consequence
  is a slightly-stale *preview* — never a bad submission, because `fire` re-runs
  every check itself before sending.
- **Exit-code vocabulary is single-sourced.** `dryrun` reuses `fire.ExitCode`
  via `from fastform.fire import ExitCode` (a read-only import; `fire.py`'s
  `main()` is guarded by `if __name__ == "__main__"`, so importing runs no
  submission logic). This keeps the meaning of each numeric code identical
  across both tools rather than duplicating eight constants that must stay in
  sync. `dryrun` uses the subset {0, 2, 4, 6, 7} and never emits 1/3/5 (REJECTED,
  CLOSED, UNDETERMINED) — those are *send-result* codes, and dry-run never sends.
  Note: code **0** means "request built and ready to fire" for `dryrun`, versus
  "recorded" for `fire` — the same code, a stage-appropriate meaning.

## Testing

Consistent with the project rule that no test touches the network:

- **Redaction** is the highest-value unit test: given a `RequestBlob` with a
  known `Cookie` header, the rendered preview must not contain the cookie value
  and must report the correct count. A regression here leaks secrets, so it is
  worth an explicit, targeted test.
- **Preview rendering** of a known `RequestBlob` produces the expected body line
  and header lines (pure function of the blob — no network).
- End-to-end orchestration is **not** re-tested against a live form; the stages
  it calls are already covered by their own module tests, and the tool adds only
  sequencing plus rendering. A single offline test that drives the render path
  from a committed viewform fixture (via the existing parse/match/compile chain)
  is sufficient to prove the wiring.

## Out of scope

- Resolving `forms.gle` short links (still deferred, as in `fire`).
- Any change to `fire.py`, the classifier, or the transport layer.
- Phases 5–8 (calibration, retry discipline, the daemon).
