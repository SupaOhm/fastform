# race `--send-lead` — design

**Date:** 2026-08-08
**Status:** design, pending review

## Problem

`race` heartbeats a warm connection until the target open time `T`, then begins
firing at `T` (`race.py:210-227`). Because Google stamps the response's
Timestamp at server-receipt (see the shortlink/probe thread), the earliest a
POST can be *accepted* is `T + one-way-network`: a POST that leaves at `T`
arrives strictly after `T`. To have a request already in flight the instant the
form opens, firing must begin a little *before* `T`.

Pre-`T` firing is safe: while the form is still closed, each tick GETs, fails to
parse (or hits `MissingToken`), and returns `(False, NOT_OPEN)` — no POST, no
row. The mechanism only lets a request be mid-flight at the open instant.

## Non-goals

- **No auto-computed offset.** The lead is not derived from measured latency or
  a running median. It is an explicit user-set number, exactly like `--at`
  (`-t`) and `--interval` (`-i`). The program does not decide it.
- No change to the stop table, the attempt cap, `--on-unknown`, or classify.

## Design

New flag on `fastform.race`:

```
-s, --send-lead   seconds before T to begin firing (default 0.0)
```

Default `0.0` → behaviour is byte-for-byte today's: heartbeat until `T`, fire
from `T`. Opt-in only.

Let `fire_start = T − send_lead`. The change is where firing begins:

- **Today:** heartbeat until `T`; poll window `[T, T + deadline]`.
- **With the flag:** heartbeat until `fire_start`; poll window
  `[fire_start, T + deadline]`.

The deadline stays anchored to `T` (still "seconds after target"); only the
start moves earlier. The pre-warm arm time (`T − lead`) is unchanged.

### Validation

`send_lead` must satisfy `0 ≤ send_lead ≤ lead`. Firing cannot start before the
connection is warmed (`T − lead`). On violation: print a clear message and exit
`CONFIG` (7), consistent with the other pre-flight config errors in `main`.

### Visibility

The startup line adds the value so a pre-`T` start is never a surprise:

```
target 17:59:30  send-lead 0.25s  account 'Profile 5'  on-unknown=retry  max=2
```

## Structure / where it changes

All in `fastform/race.py:main`, plus the arg parser:

1. Add the `-s/--send-lead` argument (default `0.0`).
2. After `target` is parsed and `lead` is known, validate the bound; on failure
   return `CONFIG`.
3. Compute `fire_start = target − timedelta(seconds=send_lead)`.
4. Change the heartbeat loop's stop condition from `target` to `fire_start`
   (`race.py:215,217`).
5. Add `send-lead` to the startup print (`race.py:208`).

`race_loop`, `_attempt`, `next_action`, and the deadline expression are
untouched — `race_loop` simply begins whenever the heartbeat loop exits, which
is now `fire_start`.

## Testing (offline, unittest)

The timing seam is already injected (`_sleep_until`/heartbeat use real time, but
the *decision* is pure arithmetic). Add:

- **`fire_start` arithmetic:** a small helper or inline check — `T − send_lead`
  for a representative `T`; `send_lead=0` gives `fire_start == T`.
- **Validation:** `send_lead > lead` and `send_lead < 0` each exit `CONFIG`;
  `main(["--help"])` lists `--send-lead`.
- **Default preserves behaviour:** with no `-s`, the computed `fire_start`
  equals `target` (regression guard that opt-in is truly opt-in).

Follow the existing `test_race.py` conventions — no network, drive `main` with
argv and assert exit codes; test the bound with a target far enough in the
future that `main` returns before any real sleep matters, or factor the
validation into a pure function tested directly.

## Success criteria

- `python3 -m fastform.race -u <url> -t <T>` behaves exactly as before (no `-s`).
- `-s 0.25` makes firing begin at `T − 0.25s`; the deadline is still `T + 60s`.
- `-s` greater than `--lead` (or negative) exits `CONFIG` with a clear message.
- The startup line shows the send-lead value.
- No new module; `fire` untouched; single-shot/`max-attempts` guarantees intact.
