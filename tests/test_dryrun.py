import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dryrun  # noqa: E402


class TestRedactCookie(unittest.TestCase):
    def test_counts_semicolon_separated_pairs(self):
        self.assertEqual(
            dryrun.redact_cookie("SID=a; HSID=b; SSID=c"),
            "<live session — 3 cookies, hidden>",
        )

    def test_hides_the_value(self):
        out = dryrun.redact_cookie("SID=super-secret-value")
        self.assertNotIn("super-secret-value", out)

    def test_single_cookie(self):
        self.assertEqual(
            dryrun.redact_cookie("SID=only"),
            "<live session — 1 cookies, hidden>",
        )


if __name__ == "__main__":
    unittest.main()
