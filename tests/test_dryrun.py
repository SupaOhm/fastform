import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dryrun  # noqa: E402

from fastform import compile as compile_mod  # noqa: E402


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


class TestRenderRequest(unittest.TestCase):
    def _blob(self):
        return compile_mod.RequestBlob(
            host="docs.google.com",
            path="/forms/d/e/ABC/formResponse",
            body="entry.1=Alice&token=TOK&tag=TAG",
            headers={
                "Cookie": "SID=super-secret; HSID=b",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )

    def test_redacts_cookie_value(self):
        out = dryrun.render_request(self._blob())
        self.assertNotIn("super-secret", out)
        self.assertIn("<live session — 2 cookies, hidden>", out)

    def test_shows_post_line_and_body(self):
        out = dryrun.render_request(self._blob())
        self.assertIn("POST /forms/d/e/ABC/formResponse", out)
        self.assertIn("entry.1=Alice&token=TOK&tag=TAG", out)

    def test_non_cookie_headers_shown_verbatim(self):
        out = dryrun.render_request(self._blob())
        self.assertIn("Content-Type: application/x-www-form-urlencoded", out)


if __name__ == "__main__":
    unittest.main()
