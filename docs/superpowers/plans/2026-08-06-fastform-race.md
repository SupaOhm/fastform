# fastform race-fire mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `fastform/race.py` (`python3 -m fastform.race`) — schedule a submission for a target time, pre-warm the connection, then poll until one POST is accepted, stopping the instant it lands.

**Architecture:** A new module that reuses the existing pipeline (`cookies`, `parse`, `match`, `compile`, `transport`, `classify`) and `fire.ExitCode`/`fire.load_profile`. All decision logic is factored into pure functions (`parse_target_time`, `outcome_to_signal`, `next_action`) plus a driver (`race_loop`) that takes an injected attempt function and clock, so the whole thing is testable with no network. `fire.py` is not modified.

**Tech Stack:** Python 3.11+ stdlib only, `unittest`.

**Design spec:** `docs/superpowers/specs/2026-08-06-fastform-race-design.md`

## Global Constraints

- **Python 3.11+, stdlib only.** No third-party packages.
- **Tests use `unittest`, not pytest.** Run: `python3 -m unittest discover -s tests -v`.
- **No network in any test.** Pure functions and the driver (with injected clock/attempt) cover the logic; `main` is verified by a `--help` smoke check only.
- **`race` is the one module permitted to send more than once.** `fire.py` keeps its single-shot invariant and is not modified. Race's multi-send is bounded by the stop table (`next_action`), the `--max-attempts` cap (total POSTs), and the `--deadline`.
- **Duplicate-safety rules are absolute:** stop on RECORDED (win) and on UNKNOWN unless `--on-unknown retry`; a POST always counts toward the attempt cap.
- **Reuse `fire.ExitCode`** via read-only import; do not define new exit codes.

---

## File Structure

- **Create:** `fastform/race.py` — the race entrypoint and its logic.
- **Create:** `tests/test_race.py` — unit tests for the pure functions and the driver loop.

Run as a package module (`python3 -m fastform.race`), so — unlike `tools/dryrun.py` — no `sys.path` bootstrap is needed; `from fastform import …` resolves normally.

---

### Task 1: Enums and pure decision functions

**Files:**
- Create: `fastform/race.py`
- Test: `tests/test_race.py`

**Interfaces:**
- Consumes: `fastform.classify.Outcome`; `fastform.fire.ExitCode`.
- Produces: `Signal` enum, `Action` enum, `_EXIT` map, `parse_target_time(at_str, now) -> datetime`, `outcome_to_signal(Outcome) -> Signal`, `next_action(signal, on_unknown) -> Action`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_race.py`:

```python
import unittest
from datetime import datetime

from fastform import race
from fastform.classify import Outcome
from fastform.fire import ExitCode
from fastform.race import Action, Signal


class TestParseTargetTime(unittest.TestCase):
    def test_future_time_today(self):
        now = datetime(2026, 8, 6, 17, 0, 0)
        self.assertEqual(
            race.parse_target_time("17:59:30", now),
            datetime(2026, 8, 6, 17, 59, 30),
        )

    def test_past_time_raises(self):
        now = datetime(2026, 8, 6, 18, 0, 0)
        with self.assertRaises(ValueError):
            race.parse_target_time("17:59:30", now)

    def test_bad_format_raises(self):
        with self.assertRaises(ValueError):
            race.parse_target_time("1759", datetime(2026, 8, 6, 1, 0, 0))


class TestOutcomeToSignal(unittest.TestCase):
    def test_recorded(self):
        self.assertIs(race.outcome_to_signal(Outcome.RECORDED), Signal.RECORDED)

    def test_already_responded_is_a_win(self):
        self.assertIs(race.outcome_to_signal(Outcome.ALREADY_RESPONDED), Signal.RECORDED)

    def test_rejected(self):
        self.assertIs(race.outcome_to_signal(Outcome.REJECTED), Signal.REJECTED)

    def test_closed(self):
        self.assertIs(race.outcome_to_signal(Outcome.CLOSED), Signal.CLOSED)

    def test_auth(self):
        self.assertIs(race.outcome_to_signal(Outcome.AUTH_FAIL), Signal.AUTH)

    def test_unknown(self):
        self.assertIs(race.outcome_to_signal(Outcome.UNKNOWN), Signal.UNKNOWN)


class TestNextAction(unittest.TestCase):
    def test_recorded_wins(self):
        self.assertIs(race.next_action(Signal.RECORDED, "retry"), Action.WIN)

    def test_auth_and_blocked_stop(self):
        self.assertIs(race.next_action(Signal.AUTH, "retry"), Action.STOP)
        self.assertIs(race.next_action(Signal.BLOCKED, "retry"), Action.STOP)

    def test_not_open_closed_rejected_retry(self):
        for sig in (Signal.NOT_OPEN, Signal.CLOSED, Signal.REJECTED):
            self.assertIs(race.next_action(sig, "retry"), Action.RETRY)

    def test_unknown_respects_policy(self):
        self.assertIs(race.next_action(Signal.UNKNOWN, "stop"), Action.STOP)
        self.assertIs(race.next_action(Signal.UNKNOWN, "retry"), Action.RETRY)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_race -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'fastform.race'`.

- [ ] **Step 3: Write the implementation**

Create `fastform/race.py`:

```python
"""Scheduled multi-attempt submission for a race with an unknown open time.

Unlike fire.py — which sends exactly once — this module is deliberately allowed
to send more than once, to catch a form that opens at an unknown instant. The
duplicate-row risk that creates (Google Forms has no server-side dedupe) is held
in check by three guards: it stops the moment a send is RECORDED, it does not
retry on an ambiguous UNKNOWN unless told to, and --max-attempts caps the total
number of POSTs. fire.py is left untouched.
"""

import argparse
import sys
import time as time_mod
import urllib.parse
from datetime import datetime, timedelta
from enum import Enum

from fastform import compile as compile_mod
from fastform import cookies, match, parse
from fastform.classify import Outcome, classify
from fastform.fire import ExitCode, load_profile
from fastform.transport import WarmConnection


class Signal(Enum):
    """One iteration's result, unified across the GET-check and the POST."""

    RECORDED = "recorded"  # a send was confirmed — win
    NOT_OPEN = "not_open"  # GET showed closed/unparseable — poll, no attempt spent
    REJECTED = "rejected"  # a send was not recorded — retry
    CLOSED = "closed"      # a send returned the closed page — poll
    UNKNOWN = "unknown"    # a send timed out — may or may not have landed
    AUTH = "auth"          # signed out — cannot submit
    BLOCKED = "blocked"    # gaps/blockers — cannot build a correct request


class Action(Enum):
    WIN = "win"
    RETRY = "retry"
    STOP = "stop"


#: Signal -> process exit code, used whenever the loop stops or times out.
_EXIT = {
    Signal.RECORDED: ExitCode.OK,
    Signal.REJECTED: ExitCode.REJECTED,
    Signal.CLOSED: ExitCode.CLOSED,
    Signal.NOT_OPEN: ExitCode.CLOSED,
    Signal.UNKNOWN: ExitCode.UNDETERMINED,
    Signal.AUTH: ExitCode.AUTH,
    Signal.BLOCKED: ExitCode.GAPS,
}


def parse_target_time(at_str: str, now: datetime) -> datetime:
    """`"HH:MM:SS"` -> today's datetime at that time. Raises if already past."""
    parts = at_str.split(":")
    if len(parts) != 3:
        raise ValueError(f"time must be HH:MM:SS, got {at_str!r}")
    hh, mm, ss = (int(p) for p in parts)
    target = now.replace(hour=hh, minute=mm, second=ss, microsecond=0)
    if target <= now:
        raise ValueError(f"target time {at_str} is already past")
    return target


def outcome_to_signal(outcome: Outcome) -> Signal:
    """Map a classify() Outcome (from a real POST) onto a race Signal."""
    if outcome in (Outcome.RECORDED, Outcome.ALREADY_RESPONDED):
        return Signal.RECORDED
    if outcome is Outcome.REJECTED:
        return Signal.REJECTED
    if outcome is Outcome.CLOSED:
        return Signal.CLOSED
    if outcome is Outcome.AUTH_FAIL:
        return Signal.AUTH
    return Signal.UNKNOWN


def next_action(signal: Signal, on_unknown: str) -> Action:
    """The stop table. The attempt cap and deadline are enforced by race_loop."""
    if signal is Signal.RECORDED:
        return Action.WIN
    if signal in (Signal.AUTH, Signal.BLOCKED):
        return Action.STOP
    if signal in (Signal.NOT_OPEN, Signal.CLOSED, Signal.REJECTED):
        return Action.RETRY
    if signal is Signal.UNKNOWN:
        return Action.STOP if on_unknown == "stop" else Action.RETRY
    return Action.STOP
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_race -v`
Expected: PASS (all `TestParseTargetTime`, `TestOutcomeToSignal`, `TestNextAction`).

- [ ] **Step 5: Commit**

```bash
git add fastform/race.py tests/test_race.py
git commit -m "feat(race): signals, exit map, and pure decision functions"
```

---

### Task 2: `race_loop` driver

**Files:**
- Modify: `fastform/race.py`
- Test: `tests/test_race.py`

**Interfaces:**
- Consumes: `next_action`, `_EXIT`, `Signal`, `Action`, `ExitCode`.
- Produces: `race_loop(attempt, now_fn, sleep_fn, *, deadline_at, interval, max_attempts, on_unknown) -> int`. `attempt()` returns `(attempted: bool, signal: Signal)`; `attempted` is True only when a POST was sent. `now_fn`/`sleep_fn` are injected so no real time passes in tests. Returns a process exit code.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_race.py`:

```python
from datetime import timedelta


def _clock(start):
    """A fake clock: now_fn reads it, sleep_fn advances it. No real time passes."""
    state = {"t": start}
    return (lambda: state["t"],
            lambda secs: state.__setitem__("t", state["t"] + timedelta(seconds=secs)))


class TestRaceLoop(unittest.TestCase):
    START = datetime(2026, 8, 6, 18, 0, 0)

    def _run(self, results, *, max_attempts=2, on_unknown="retry", interval=0.25, deadline=60):
        now_fn, sleep_fn = _clock(self.START)
        it = iter(results)
        return race.race_loop(
            lambda: next(it),
            now_fn, sleep_fn,
            deadline_at=self.START + timedelta(seconds=deadline),
            interval=interval, max_attempts=max_attempts, on_unknown=on_unknown,
        )

    def test_polls_closed_then_wins(self):
        code = self._run([
            (False, Signal.NOT_OPEN),
            (False, Signal.NOT_OPEN),
            (True, Signal.RECORDED),
        ])
        self.assertEqual(code, int(ExitCode.OK))

    def test_unknown_stop_policy_stops_after_one(self):
        code = self._run([(True, Signal.UNKNOWN)], on_unknown="stop")
        self.assertEqual(code, int(ExitCode.UNDETERMINED))

    def test_unknown_retry_policy_can_still_win(self):
        code = self._run(
            [(True, Signal.UNKNOWN), (True, Signal.RECORDED)],
            on_unknown="retry", max_attempts=2,
        )
        self.assertEqual(code, int(ExitCode.OK))

    def test_rejected_stops_at_attempt_cap(self):
        code = self._run(
            [(True, Signal.REJECTED), (True, Signal.REJECTED)],
            max_attempts=2,
        )
        self.assertEqual(code, int(ExitCode.REJECTED))

    def test_polling_closed_does_not_burn_the_cap(self):
        # Many not-open GETs (attempted=False) then a win — the cap is 1, but
        # only the single POST counts, so the win still lands.
        code = self._run(
            [(False, Signal.NOT_OPEN)] * 5 + [(True, Signal.RECORDED)],
            max_attempts=1,
        )
        self.assertEqual(code, int(ExitCode.OK))

    def test_deadline_reached_while_closed(self):
        # Always not-open; a coarse interval walks the clock past the deadline.
        code = self._run([(False, Signal.NOT_OPEN)] * 10, interval=30, deadline=60)
        self.assertEqual(code, int(ExitCode.CLOSED))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m unittest tests.test_race.TestRaceLoop -v`
Expected: FAIL — `AttributeError: module 'fastform.race' has no attribute 'race_loop'`.

- [ ] **Step 3: Write the implementation**

Add to `fastform/race.py` (after `next_action`):

```python
def race_loop(attempt, now_fn, sleep_fn, *, deadline_at, interval, max_attempts, on_unknown):
    """Drive attempts until a win, a stop, the attempt cap, or the deadline.

    `attempt()` returns `(attempted: bool, signal: Signal)`; only a real POST
    sets `attempted=True` and counts toward `max_attempts`. Returns an exit code.
    """
    attempts = 0
    last = Signal.NOT_OPEN
    while now_fn() < deadline_at:
        attempted, signal = attempt()
        last = signal
        if attempted:
            attempts += 1
        action = next_action(signal, on_unknown)
        if action is Action.WIN:
            return int(ExitCode.OK)
        if action is Action.STOP:
            return int(_EXIT[signal])
        if attempts >= max_attempts:  # a RETRY that has exhausted the send cap
            return int(_EXIT[signal])
        sleep_fn(interval)
    return int(_EXIT[last])
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m unittest tests.test_race -v`
Expected: PASS (all Task 1 tests plus the 6 `TestRaceLoop` tests).

- [ ] **Step 5: Commit**

```bash
git add fastform/race.py tests/test_race.py
git commit -m "feat(race): bounded poll loop with injected clock and attempt"
```

---

### Task 3: `_attempt`, `main`, and the CLI

**Files:**
- Modify: `fastform/race.py`
- Test: `tests/test_race.py`

**Interfaces:**
- Consumes: everything above; `cookies`, `parse`, `match`, `compile_mod`, `classify`, `WarmConnection`, `load_profile`.
- Produces: `_attempt(conn, cookie, url, force) -> (bool, Signal)`; `_sleep_until(when)`; `main(argv=None) -> int`.

- [ ] **Step 1: Write the failing test (`--help` smoke)**

Add to `tests/test_race.py`:

```python
import contextlib
import io


class TestCli(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            race.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--at", "--lead", "--interval", "--deadline",
                     "--on-unknown", "--max-attempts", "--profile"):
            self.assertIn(flag, out)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python3 -m unittest tests.test_race.TestCli -v`
Expected: FAIL — `AttributeError: module 'fastform.race' has no attribute 'main'`.

- [ ] **Step 3: Write the implementation**

Add to `fastform/race.py` (after `race_loop`):

```python
def _attempt(conn, cookie: str, url: str, force: bool):
    """One GET-check-then-maybe-POST cycle. Returns (attempted, Signal)."""
    parts = urllib.parse.urlsplit(url)
    path = parts.path + ("?" + parts.query if parts.query else "")
    try:
        page = conn.get(path, cookie)
    except OSError:
        return (False, Signal.NOT_OPEN)  # transient — poll again, nothing sent

    if parse.requires_sign_in(page.body):
        return (False, Signal.AUTH)
    try:
        spec = parse.parse(page.body, url)
    except parse.NotParseable:
        return (False, Signal.NOT_OPEN)  # closed / not open yet

    filled = match.fill(spec, match.load_bank())
    if filled.blockers or (filled.gaps and not force):
        return (False, Signal.BLOCKED)

    email = parse.signed_in_email(page.body)
    try:
        blob = compile_mod.build(spec, filled, cookie, email=email)
    except compile_mod.MissingToken:
        return (False, Signal.NOT_OPEN)  # page not fully ready — poll again

    try:
        result = conn.send(blob)
    except OSError:
        return (True, Signal.UNKNOWN)  # sent, but no reply — may or may not have landed
    return (True, outcome_to_signal(classify(result.status, result.location, result.body)))


def _sleep_until(when: datetime) -> None:
    delta = (when - datetime.now()).total_seconds()
    if delta > 0:
        time_mod.sleep(delta)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="fastform.race",
        description="Fire the submission at a scheduled time, polling until it lands.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-t", "--at", required=True, help="target time today, HH:MM:SS")
    ap.add_argument("-l", "--lead", type=float, default=30.0, help="seconds before T to pre-warm")
    ap.add_argument("-i", "--interval", type=float, default=0.25, help="seconds between attempts")
    ap.add_argument("-d", "--deadline", type=float, default=60.0, help="seconds after T to keep trying")
    ap.add_argument("-k", "--on-unknown", choices=["retry", "stop"], default="retry")
    ap.add_argument("-n", "--max-attempts", type=int, default=2, help="cap on total POST sends")
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    ap.add_argument("--force", action="store_true", help="fire even with unmatched required answers")
    args = ap.parse_args(argv)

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
        target = parse_target_time(args.at, datetime.now())
    except ValueError as exc:
        print(f"BAD TIME: {exc}")
        return int(ExitCode.CONFIG)

    try:
        cookie = cookies.cookie_header_from_chrome(profile)
    except cookies.ChromeCookieError as exc:
        print(f"COOKIE ERROR: {exc}")
        return int(ExitCode.CONFIG)

    parts = urllib.parse.urlsplit(args.url)
    heartbeat_path = parts.path + ("?" + parts.query if parts.query else "")
    print(f"target {target:%H:%M:%S}  account {profile!r}  on-unknown={args.on_unknown}  max={args.max_attempts}")

    _sleep_until(target - timedelta(seconds=args.lead))
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        # Heartbeat the warm connection until the target instant.
        while datetime.now() < target:
            time_mod.sleep(min(5.0, max(0.0, (target - datetime.now()).total_seconds())))
            if datetime.now() < target:
                conn.heartbeat(heartbeat_path, cookie)
        code = race_loop(
            lambda: _attempt(conn, cookie, args.url, args.force),
            datetime.now,
            time_mod.sleep,
            deadline_at=target + timedelta(seconds=args.deadline),
            interval=args.interval,
            max_attempts=args.max_attempts,
            on_unknown=args.on_unknown,
        )
    except OSError as exc:
        print(f"NETWORK ERROR during pre-warm: {exc}")
        return int(ExitCode.UNDETERMINED)
    finally:
        conn.close()

    print(f"result   exit={code}")
    return code


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the full suite**

Run: `python3 -m unittest discover -s tests -v`
Expected: PASS — all pre-existing tests plus every `test_race` test.

- [ ] **Step 5: Manual smoke check**

Run: `python3 -m fastform.race --help`
Expected: usage text listing `-u/--url`, `-t/--at`, `-l/--lead`, `-i/--interval`, `-d/--deadline`, `-k/--on-unknown`, `-n/--max-attempts`, `-p/--profile`, `--force`.

Optional operator check (real form + configured profile, not CI): `python3 -m fastform.race -u "<url>" -t <a-few-seconds-from-now>` waits, pre-warms, fires, and prints `result exit=…`.

- [ ] **Step 6: Commit**

```bash
git add fastform/race.py tests/test_race.py
git commit -m "feat(race): network attempt, scheduler, and CLI"
```

---

## Notes for the executor

- `main` and `_attempt` are not unit-tested against the network: every stage they call is already covered by its own module tests, and `_attempt` is a thin mapping over them. The pure functions and `race_loop` carry the risk-bearing logic and are fully tested offline. `--help` (Step 5) proves the CLI wires up.
- `main` mirrors `fire`'s pre-send stages by design (profile → cookies → GET → sign-in → parse → match → compile). The difference is the tail: a bounded poll loop instead of one `conn.send`.
- Do **not** move any of this into `fire.py`. The separation is the safety boundary.
