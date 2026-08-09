import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import calibrate  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeConnection, resp, LITERAL_BANK  # noqa: E402
import unittest.mock as _m  # noqa: E402
from fastform.classify import Outcome  # noqa: E402

_CFIX = Path(__file__).resolve().parent.parent / "fixtures"
_CURL = "https://docs.google.com/forms/d/e/TESTID/viewform"


class TestPercentiles(unittest.TestCase):
    def test_median_and_max(self):
        p = calibrate.percentiles([10, 20, 30, 40, 50])
        self.assertEqual(p["p50"], 30)
        self.assertEqual(p["max"], 50)

    def test_interpolates(self):
        p = calibrate.percentiles([100, 200, 300, 400])
        self.assertEqual(p["p50"], 250)  # halfway between 200 and 300

    def test_empty_is_zero(self):
        self.assertEqual(calibrate.percentiles([]), {"p50": 0.0, "p95": 0.0, "max": 0.0})


class TestSummarize(unittest.TestCase):
    def test_counts_recorded_and_skips_none(self):
        samples = [
            (100.0, Outcome.RECORDED),
            (200.0, Outcome.RECORDED),
            (300.0, Outcome.REJECTED),
            None,
        ]
        s = calibrate.summarize(samples)
        self.assertEqual(s["n"], 3)          # None dropped
        self.assertEqual(s["recorded"], 2)
        self.assertEqual(s["p50"], 200.0)
        self.assertEqual(s["max"], 300.0)

    def test_all_failed(self):
        s = calibrate.summarize([None, None])
        self.assertEqual(s["n"], 0)
        self.assertEqual(s["recorded"], 0)
        self.assertEqual(s["p50"], 0.0)


class TestRenderReport(unittest.TestCase):
    def test_contains_both_rows_and_savings(self):
        warm = {"n": 50, "recorded": 50, "p50": 312.0, "p95": 480.0, "max": 890.0}
        cold = {"n": 50, "recorded": 50, "p50": 640.0, "p95": 920.0, "max": 1400.0}
        out = calibrate.render_report(warm, cold)
        self.assertIn("warm", out)
        self.assertIn("cold", out)
        self.assertIn("312", out)
        self.assertIn("640", out)
        self.assertIn("recorded 50/50", out)
        self.assertIn("328", out)  # 640 - 312 warm-up savings at p50


import contextlib  # noqa: E402
import io  # noqa: E402

from fastform.fire import ExitCode  # noqa: E402


class TestYesGate(unittest.TestCase):
    def test_without_yes_refuses_and_reports_row_count(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = calibrate.main(["-u", "https://x/viewform", "-n", "10"])
        self.assertEqual(code, int(ExitCode.CONFIG))
        self.assertIn("20 real rows", buf.getvalue())  # 10 warm + 10 cold


class TestCliHelp(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            calibrate.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--samples", "--profile", "--yes"):
            self.assertIn(flag, out)


class TestOneSample(unittest.TestCase):
    def test_returns_latency_and_outcome(self):
        fake = FakeConnection(get=resp(200, body=(_CFIX / "f3-viewform.html").read_bytes()),
                              send=resp(200, body=(_CFIX / "resp-success.bin").read_bytes()))
        with _m.patch("fastform.match.load_bank", return_value=LITERAL_BANK):
            result = calibrate._one_sample(fake, "SID=x", _CURL)
        self.assertIsNotNone(result)
        _ms, outcome = result
        self.assertEqual(outcome, Outcome.RECORDED)

    def test_socket_error_returns_none(self):
        fake = FakeConnection(get=OSError("boom"))
        self.assertIsNone(calibrate._one_sample(fake, "SID=x", _CURL))


if __name__ == "__main__":
    unittest.main()
