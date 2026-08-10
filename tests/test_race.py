import contextlib
import io
import sys
import unittest
import unittest.mock as m
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from fastform import race
from fastform.classify import Outcome
from fastform.fire import ExitCode
from fastform.race import Action, Signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeConnection, resp, LITERAL_BANK  # noqa: E402

RFIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
RURL = "https://docs.google.com/forms/d/e/TESTID/viewform"


def _rf(name):
    return (RFIXTURES / name).read_bytes()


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


class TestCli(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            race.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--at", "--lead", "--interval", "--deadline",
                     "--on-unknown", "--max-attempts", "--profile"):
            self.assertIn(flag, out)


class TestComputeFireStart(unittest.TestCase):
    def test_zero_lead_is_target(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        self.assertEqual(race.compute_fire_start(t, 0.0, 30.0), t)

    def test_positive_lead_moves_earlier(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        self.assertEqual(
            race.compute_fire_start(t, 0.25, 30.0),
            t - timedelta(seconds=0.25),
        )

    def test_negative_raises(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        with self.assertRaises(ValueError):
            race.compute_fire_start(t, -1.0, 30.0)

    def test_exceeding_lead_raises(self):
        t = datetime(2026, 8, 8, 17, 59, 30)
        with self.assertRaises(ValueError):
            race.compute_fire_start(t, 31.0, 30.0)


class TestSendLeadCli(unittest.TestCase):
    def test_help_lists_send_lead(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            race.main(["--help"])
        self.assertIn("--send-lead", buf.getvalue())

    # A fixed midday "now". The CLI takes HH:MM:SS with no date and resolves it
    # against today, so a now+1h target computed near 23:59 wraps past midnight
    # and is rejected as "already past" — the test would then fail on the BAD TIME
    # branch instead of reaching the send-lead check it exists to verify.
    # Pinning FIXED_NOW near 23:59 makes this test fail again — that is the
    # proof the patch really drives race.py's clock, not a regression.
    FIXED_NOW = datetime(2026, 8, 9, 12, 0, 0)

    class _FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return TestSendLeadCli.FIXED_NOW

    def test_send_lead_over_lead_exits_config(self):
        future = (self.FIXED_NOW + timedelta(hours=1)).strftime("%H:%M:%S")
        buf = io.StringIO()
        with mock.patch.object(race, "datetime", self._FixedClock), \
             contextlib.redirect_stdout(buf):
            code = race.main([
                "-u", "https://docs.google.com/forms/d/e/ID/viewform",
                "-t", future, "-p", "Profile 1", "-l", "30", "-s", "40",
            ])
        self.assertEqual(code, int(ExitCode.CONFIG))
        self.assertIn("send-lead", buf.getvalue())


class TestAttempt(unittest.TestCase):
    """race._attempt() is the deliberately multi-shot GET-then-maybe-POST cycle.
    Every non-send branch must issue ZERO sends; the two send branches issue
    exactly one. conn is a plain parameter, so no monkeypatch is needed for it —
    only match.load_bank is patched (no config read)."""

    def _attempt(self, fake, *, force=False):
        with m.patch("fastform.match.load_bank", return_value=LITERAL_BANK):
            return race._attempt(fake, "SID=test", RURL, force)

    def test_get_oserror_is_not_open_no_send(self):
        fake = FakeConnection(get=OSError("reset"))
        self.assertEqual(self._attempt(fake), (False, Signal.NOT_OPEN))
        self.assertNotIn("send", fake.calls)

    def test_signed_out_is_auth_no_send(self):
        fake = FakeConnection(get=resp(200, body=b'<div data-sign-in-to-continue="true"></div>'))
        self.assertEqual(self._attempt(fake), (False, Signal.AUTH))
        self.assertNotIn("send", fake.calls)

    def test_not_parseable_is_not_open_no_send(self):
        fake = FakeConnection(get=resp(200, body=b"<html>closed</html>"))
        self.assertEqual(self._attempt(fake), (False, Signal.NOT_OPEN))
        self.assertNotIn("send", fake.calls)

    def test_blockers_are_blocked_no_send(self):
        # force=True neutralizes the gaps arm (filled.gaps and not force),
        # so BLOCKED can only come from filled.blockers.
        fake = FakeConnection(get=resp(200, body=_rf("f4-viewform.html")))
        self.assertEqual(self._attempt(fake, force=True), (False, Signal.BLOCKED))
        self.assertNotIn("send", fake.calls)

    def test_gaps_without_force_are_blocked_no_send(self):
        fake = FakeConnection(get=resp(200, body=_rf("f3-viewform.html")))
        self.assertEqual(self._attempt(fake, force=False), (False, Signal.BLOCKED))
        self.assertNotIn("send", fake.calls)

    def test_missing_token_is_not_open_no_send(self):
        body = b"<script>var FB_PUBLIC_LOAD_DATA_ = [null,[null,[]]];</script>"
        fake = FakeConnection(get=resp(200, body=body))
        self.assertEqual(self._attempt(fake), (False, Signal.NOT_OPEN))
        self.assertNotIn("send", fake.calls)

    def test_send_oserror_is_unknown_attempted_once(self):
        fake = FakeConnection(get=resp(200, body=_rf("f3-viewform.html")),
                              send=OSError("timeout"))
        self.assertEqual(self._attempt(fake, force=True), (True, Signal.UNKNOWN))
        self.assertEqual(fake.calls.count("send"), 1)

    def test_send_success_is_recorded_once(self):
        fake = FakeConnection(get=resp(200, body=_rf("f3-viewform.html")),
                              send=resp(200, body=_rf("resp-success.bin")))
        self.assertEqual(self._attempt(fake, force=True), (True, Signal.RECORDED))
        self.assertEqual(fake.calls.count("send"), 1)


if __name__ == "__main__":
    unittest.main()
