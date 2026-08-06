import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import probe  # noqa: E402


class TestThrottleKind(unittest.TestCase):
    def test_429_and_403_are_hard(self):
        self.assertEqual(probe.throttle_kind(429, None, b"", 100, 100, 10), "hard")
        self.assertEqual(probe.throttle_kind(403, None, b"", 100, 100, 10), "hard")

    def test_sorry_redirect_is_hard(self):
        self.assertEqual(
            probe.throttle_kind(302, "https://www.google.com/sorry/index", b"", 100, 100, 10),
            "hard",
        )

    def test_body_marker_is_hard(self):
        self.assertEqual(
            probe.throttle_kind(200, None, b"...unusual traffic...", 100, 100, 10),
            "hard",
        )

    def test_latency_spike_is_soft_after_warmup(self):
        # 400ms vs 100ms median, >=5 samples -> soft
        self.assertEqual(probe.throttle_kind(200, None, b"", 400, 100, 5), "soft")

    def test_no_spike_before_warmup(self):
        # same spike, but only 4 prior samples -> not flagged
        self.assertEqual(probe.throttle_kind(200, None, b"", 400, 100, 4), "")

    def test_within_3x_is_clean(self):
        self.assertEqual(probe.throttle_kind(200, None, b"", 250, 100, 10), "")

    def test_ordinary_ok_is_clean(self):
        self.assertEqual(probe.throttle_kind(200, None, b"", 100, 100, 10), "")


class TestPercentiles(unittest.TestCase):
    def test_median_and_max(self):
        p = probe.percentiles([10, 20, 30, 40, 50])
        self.assertEqual(p["p50"], 30)
        self.assertEqual(p["max"], 50)

    def test_empty_is_zero(self):
        self.assertEqual(probe.percentiles([]), {"p50": 0.0, "p95": 0.0, "max": 0.0})


class TestStatusHistogram(unittest.TestCase):
    def test_counts_by_status(self):
        samples = [
            probe.Sample(0, 100, 200, None, ""),
            probe.Sample(1, 100, 200, None, ""),
            probe.Sample(2, 100, 429, None, "hard"),
        ]
        self.assertEqual(probe.status_histogram(samples), {200: 2, 429: 1})


class TestRedirectDestinations(unittest.TestCase):
    def test_counts_by_location(self):
        samples = [
            probe.Sample(0, 100, 200, None, ""),
            probe.Sample(1, 100, 302, "https://x/a", ""),
            probe.Sample(2, 100, 302, "https://x/a", ""),
            probe.Sample(3, 100, 302, "https://y/b", ""),
        ]
        self.assertEqual(
            probe.redirect_destinations(samples),
            {"https://x/a": 2, "https://y/b": 1},
        )

    def test_none_when_no_redirects(self):
        samples = [probe.Sample(0, 100, 200, None, "")]
        self.assertEqual(probe.redirect_destinations(samples), {})


class TestVerdict(unittest.TestCase):
    def test_safe_when_clean(self):
        self.assertIn("SAFE", probe.verdict(0, 0, None, 0.25, 60))

    def test_soft_when_only_spikes(self):
        v = probe.verdict(0, 3, None, 0.25, 60)
        self.assertIn("SOFT", v)

    def test_throttled_when_hard(self):
        v = probe.verdict(2, 0, 48000.0, 0.25, 60)
        self.assertIn("THROTTLED", v)
        self.assertIn("48", v)  # ~48s to first hard signal


class TestRenderReport(unittest.TestCase):
    def test_contains_counts_and_verdict(self):
        samples = [probe.Sample(i, 100 + i, 200, None, "") for i in range(5)]
        out = probe.render_report(
            "https://docs.google.com/forms/d/e/ID/viewform", "Profile 5",
            samples, 0.25, 60,
        )
        self.assertIn("200", out)
        self.assertIn("SAFE", out)
        self.assertIn("Profile 5", out)
        self.assertNotIn("redirect", out)  # no 302s -> no redirect line

    def test_shows_redirect_destinations(self):
        samples = [
            probe.Sample(0, 100, 200, None, ""),
            probe.Sample(1, 120, 302, "https://docs.google.com/forms/x", ""),
        ]
        out = probe.render_report(
            "https://docs.google.com/forms/d/e/ID/viewform", "Profile 5",
            samples, 0.25, 60,
        )
        self.assertIn("redirect", out)
        self.assertIn("https://docs.google.com/forms/x", out)


import contextlib  # noqa: E402
import io  # noqa: E402


class FakeResp:
    def __init__(self, status=200, location=None, body=b"", elapsed_ms=100.0):
        self.status = status
        self.location = location
        self.body = body
        self.elapsed_ms = elapsed_ms


class Clock:
    """Advances a fixed step each call; one now() call per loop iteration."""

    def __init__(self, step):
        self.t = 0.0
        self.step = step

    def now(self):
        t = self.t
        self.t += self.step
        return t


class TestProbeLoop(unittest.TestCase):
    def test_runs_until_duration_and_classifies(self):
        responses = iter([
            FakeResp(elapsed_ms=100),
            FakeResp(elapsed_ms=100),
            FakeResp(status=429, elapsed_ms=100),
        ])
        clock = Clock(step=1.0)
        slept = []
        samples = probe.probe_loop(
            lambda: next(responses),
            clock.now,
            slept.append,
            interval=0.25,
            duration=3.5,  # start=0; while-checks at 1,2,3 run, 4 breaks -> 3 iters
        )
        self.assertEqual([s.index for s in samples], [0, 1, 2])
        self.assertEqual(samples[2].kind, "hard")  # the 429
        self.assertEqual(slept, [0.25, 0.25, 0.25])

    def test_first_two_never_spike(self):
        # A huge latency on sample 1 cannot be a spike (no warm-up yet).
        responses = iter([FakeResp(elapsed_ms=9999), FakeResp(elapsed_ms=100)])
        clock = Clock(step=1.0)
        samples = probe.probe_loop(
            lambda: next(responses), clock.now, lambda _s: None,
            interval=0.25, duration=2.5,
        )
        self.assertEqual(samples[0].kind, "")


class TestCliHelp(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            probe.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--interval", "--duration", "--profile"):
            self.assertIn(flag, out)
        self.assertNotIn("--yes", out)  # GET-only: no confirmation gate exists


if __name__ == "__main__":
    unittest.main()
