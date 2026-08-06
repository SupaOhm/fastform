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
