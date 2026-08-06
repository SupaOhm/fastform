# fastform race-fire mode — design

**Date:** 2026-08-06
**Status:** approved (design), pending implementation plan
**Scope:** one new module, `fastform/race.py` (+ `python3 -m fastform.race`). No changes to `fastform/fire.py`.

## Goal

Fire the form submission at a scheduled moment to win a race (≈1000 entrants,
first valid submissions win), when the form's open time is not known precisely —
the form may be closed until the target instant and open at it. The operator
starts the tool ahead of time, and it pre-warms the connection, then polls from
the target time until one submission is accepted, stopping the instant it lands.

## Why a separate module (not a flag on `fire`)

`fire.py` holds a hard safety invariant: *exactly one `conn.send`, no retry
path*, because Google Forms has no server-side dedupe and a stray retry appends
a duplicate row. Race mode deliberately sends more than once (it must, to catch
an unknown open moment), so it must NOT live inside `fire`. It is a separate,
clearly-named module that reuses the same pipeline but owns its own — bounded,
disciplined — multi-attempt logic. `fire` stays the single-shot manual path.

## The core problem: UNKNOWN is unresolvable

Three measured facts from the project (see CLAUDE.md) shape the whole design:

1. **No server-side duplicate protection.** Every accepted POST appends a row.
   "Limit to 1 response" does not bind a direct POST.
2. **No already-responded state.** After an ambiguous send, *nothing* can be
   queried to learn whether a row landed — not a re-GET, not a status check.
   Only the response sheet knows, which a racer usually cannot see mid-race.
3. **Classification is structural and reliable** on any real response
   (RECORDED / REJECTED / CLOSED). UNKNOWN arises only from a true timeout with
   no reply — it is rare.

Because of (2), an UNKNOWN outcome is a genuine coin-flip that cannot be
resolved programmatically. The design therefore makes the UNKNOWN policy an
explicit operator choice, defaulting to the bet that wins more often in
practice (see `--on-unknown`), and bounds the worst case with an attempt cap.

## Behavior

### Timeline

1. Parse `--at HH:MM:SS` into today's target datetime `T` (local clock). If `T`
   is already in the past, exit `7` (CONFIG) — do not guess tomorrow.
2. Resolve the Chrome profile and read live cookies **once**, at pre-warm. (The
   session token rotates on a ~minutes timescale; a race window is seconds, so a
   single read is fresh enough.)
3. At `T − lead`, open a `WarmConnection` and heartbeat it to keep the socket
   and NAT mapping alive until firing.
4. From `T` until `T + deadline`, run the poll loop.

### Poll loop (per iteration)

```
GET the form (fresh token/tag every iteration)
  ├─ requires_sign_in      → STOP, exit 4 (AUTH)
  ├─ NotParseable (closed / not open yet) → wait `interval`, re-GET   [no attempt spent]
  └─ parses (form is open):
        match answers
          ├─ blockers or (gaps and not --force) → STOP, exit 6 (GAPS)
          └─ compile → POST                                            [attempt += 1]
                classify(status, location, body):
                  ├─ RECORDED      → STOP, exit 0  (won)
                  ├─ REJECTED      → RETRY if attempts < max, else STOP exit 1
                  ├─ CLOSED        → wait `interval`, poll again (treat as not-open)
                  ├─ UNKNOWN       → --on-unknown: stop → STOP exit 5
                  │                                  retry → RETRY if attempts < max, else STOP exit 5
                  └─ AUTH_FAIL     → STOP, exit 4
Loop guards: stop when attempts ≥ max-attempts, or now ≥ T + deadline.
```

Only a **POST** counts as an attempt; polling a still-closed form (GET returns
closed/unparseable) does not consume the cap. This is what lets the tool wait
out an unknown open time cheaply while still bounding the number of sends that
could ever create a row.

### Stop table (the safety core)

| Outcome | Action | Rationale |
|---------|--------|-----------|
| RECORDED | STOP — win (exit 0) | Confirmed row; done. |
| UNKNOWN | `--on-unknown` (default retry, capped) | Cannot be resolved; operator owns the bet. |
| REJECTED | RETRY until cap (else exit 1) | Not recorded; a fresh token next loop may fix it. |
| CLOSED | Poll again | Not open yet / closed; wait for the open instant. A GET that shows closed spends no attempt; a POST that *returns* CLOSED already sent, so it counts toward the cap (conservative — such a send records no row, but bounding total POSTs is the safety rule). |
| AUTH_FAIL / sign-in | STOP (exit 4) | Cannot submit signed out. |
| gaps / blockers | STOP (exit 6) | Cannot fire a correct request. |

Retry happens **only** on definitely-not-recorded outcomes, plus the
operator-chosen UNKNOWN case. Everything is bounded by `--max-attempts` and
`--deadline`.

## The `--on-unknown` decision

UNKNOWN cannot be resolved (fact 2). The two policies trade opposite risks:

- `stop`: safe from duplicates, but loses the race if the timed-out POST had in
  fact not recorded.
- `retry` (default): wins that case, at the risk of a duplicate row if the POST
  *had* recorded.

Default is `retry` because most "first-N-win / limit-to-1" contests keep the
earliest valid entry and ignore extras (a duplicate is harmless), whereas a
silently-failed `stop` is a guaranteed loss. `--max-attempts` (default 2) caps
the worst case at one extra row. Operators who know the organizer *disqualifies*
double submissions set `--on-unknown stop`.

## CLI

`python3 -m fastform.race`

| Short | Long | Default | Purpose |
|-------|------|---------|---------|
| `-u` | `--url` | (required) | full `…/viewform` URL |
| `-t` | `--at` | (required) | target time today, `HH:MM:SS` |
| `-l` | `--lead` | 30 | seconds before `T` to pre-warm |
| `-i` | `--interval` | 0.25 | seconds between poll attempts |
| `-d` | `--deadline` | 60 | seconds after `T` to keep trying |
| `-k` | `--on-unknown` | `retry` | `retry` or `stop` |
| `-n` | `--max-attempts` | 2 | cap on total POST sends (= max rows) |
| `-p` | `--profile` | config | Chrome profile; overrides `config/profile.toml` |
| | `--force` | off | fire even with unmatched required answers (parity with `fire`) |

Example: `python3 -m fastform.race -u "<url>" -t 17:59:30`

## Exit codes

Reuses `fire.ExitCode` (no new codes): `0` recorded/won; `1` gave up with the
last POST rejected; `3` never opened before the deadline; `4` auth/sign-in; `5`
undetermined (UNKNOWN with `--on-unknown stop`, or an UNKNOWN that exhausted the
attempt cap); `6` gaps/blockers; `7` config (bad `--at`, no profile, unreadable
cookies).

## Structure and dependencies

- New file `fastform/race.py`. Imports the pipeline modules (`cookies`, `parse`,
  `match`, `compile`, `transport`) and reuses `fire.ExitCode` / `fire.load_profile`
  via read-only import. Does not modify `fire.py`.
- The multi-send logic is isolated here by design. This module — and only this
  module — is permitted to send more than once, guarded by the stop table, the
  attempt cap, and the deadline.

## Testing (no network)

All tests run offline, consistent with the project rule.

- **`parse_target_time(at_str, now) -> datetime`** — pure. `"17:59:30"` →
  today at that time; a past time raises. Tested without sleeping.
- **`next_action(outcome, attempts, max_attempts, on_unknown) -> Action`** — the
  pure stop-table function (`WIN` / `RETRY` / `STOP`). The highest-value test:
  every row of the stop table, plus the cap boundary and both `--on-unknown`
  values.
- **`race_loop(attempt, clock, sleep, ...)`** — the driver, with an injected
  `attempt()` returning `(attempted: bool, outcome)` and an injected clock/sleep
  (no real time passes). Fed sequences to prove behavior end to end:
  - `[(False, closed), (False, closed), (True, RECORDED)]` → polls twice, then
    wins on the first open POST; one attempt spent.
  - `[(True, UNKNOWN)]` with `on_unknown=stop` → stops after one attempt, exit 5.
  - `[(True, UNKNOWN), (True, RECORDED)]` with `on_unknown=retry`, `max=2` →
    retries once, then wins.
  - `[(True, REJECTED), (True, REJECTED)]` with `max=2` → stops at the cap, exit 1.
  - deadline reached while always closed → exit 3.
- The network-touching stages (cookies, `WarmConnection`, live GET/POST) are not
  re-tested here; each is already covered in its own module, and the local
  `http.server` transport tests exercise the socket path. `main` is verified by a
  `--help` smoke check.

## Caveats

- **Clock accuracy.** Firing is only as precise as the Mac's system clock;
  sync via NTP before a real race. Documented in the module help/README.
- **v2 (out of scope now):** a confirmation step for UNKNOWN is impossible here
  (fact 2), so it is intentionally not part of any future plan for this form
  type. Any future work would instead focus on shrinking UNKNOWN (tighter
  timeouts) rather than resolving it.

## Out of scope

- Changes to `fire.py`, the classifier, parse, or transport.
- Resolving `forms.gle` short links (still deferred).
- Calibration measurement of real latency (Phase 5) — this design assumes the
  existing warm-connection transport as-is.
