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
