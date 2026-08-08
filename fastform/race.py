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
from fastform import cookies, match, parse, resolve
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

#: Socket timeout for the race connection. Calibration (E7) measured a max
#: latency of ~1.3s on a quiet network, so 3s fails a genuine hang fast without
#: cutting a slow-but-alive POST — versus the 15s default, which would burn a
#: quarter of a 60s deadline on one stuck attempt.
SOCKET_TIMEOUT = 3.0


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


def compute_fire_start(target: datetime, send_lead: float, lead: float) -> datetime:
    """When to begin firing: target minus send_lead. Firing cannot start before
    the connection is warmed (target - lead), and the lead cannot be negative."""
    if send_lead < 0:
        raise ValueError(f"--send-lead must be >= 0, got {send_lead}")
    if send_lead > lead:
        raise ValueError(f"--send-lead {send_lead} exceeds --lead {lead}")
    return target - timedelta(seconds=send_lead)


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
    ap.add_argument("-s", "--send-lead", type=float, default=0.0,
                    help="seconds before T to begin firing (default 0.0)")
    ap.add_argument("-k", "--on-unknown", choices=["retry", "stop"], default="retry")
    ap.add_argument("-n", "--max-attempts", type=int, default=2, help="cap on total POST sends")
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    ap.add_argument("--force", action="store_true", help="fire even with unmatched required answers")
    args = ap.parse_args(argv)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.CONFIG)

    profile = args.profile or load_profile()

    try:
        target = parse_target_time(args.at, datetime.now())
    except ValueError as exc:
        print(f"BAD TIME: {exc}")
        return int(ExitCode.CONFIG)

    try:
        fire_start = compute_fire_start(target, args.send_lead, args.lead)
    except ValueError as exc:
        print(f"BAD SEND-LEAD: {exc}")
        return int(ExitCode.CONFIG)

    try:
        cookie = cookies.acquire_cookie_header(profile)
    except cookies.NoProfile:
        print("NO PROFILE SET. Set [chrome] profile in config/profile.toml "
              "(or pass --profile), or set [auth] method = \"stored\".")
        try:
            for prof, email in cookies.resolve_accounts():
                print(f"  {prof.name:12} {email or '(not authenticated)'}")
        except cookies.ChromeCookieError as exc:
            print(f"  (could not list profiles: {exc})")
        return int(ExitCode.CONFIG)
    except cookies.StoredCredentialMissing as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    except cookies.LiveUnsupported as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    except cookies.AuthExpired as exc:
        print(f"AUTH: {exc}")
        return int(ExitCode.AUTH)
    except cookies.ChromeCookieError as exc:
        print(f"COOKIE ERROR: {exc}")
        return int(ExitCode.CONFIG)

    parts = urllib.parse.urlsplit(args.url)
    heartbeat_path = parts.path + ("?" + parts.query if parts.query else "")
    print(f"target {target:%H:%M:%S}  send-lead {args.send_lead}s  "
          f"account {profile!r}  on-unknown={args.on_unknown}  max={args.max_attempts}")

    _sleep_until(target - timedelta(seconds=args.lead))
    conn = WarmConnection(parts.netloc, timeout=SOCKET_TIMEOUT)
    try:
        conn.connect()
        # Heartbeat the warm connection until firing begins (target - send_lead).
        while datetime.now() < fire_start:
            time_mod.sleep(min(5.0, max(0.0, (fire_start - datetime.now()).total_seconds())))
            if datetime.now() < fire_start:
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
