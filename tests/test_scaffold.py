import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import scaffold  # noqa: E402

from fastform import parse  # noqa: E402

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def spec(name):
    body = (FIX / name).read_bytes()
    return parse.parse(body, "https://docs.google.com/forms/d/e/ID/viewform")


class TestTypeLabel(unittest.TestCase):
    def test_known_and_unknown(self):
        self.assertEqual(scaffold.type_label(0), "short text")
        self.assertEqual(scaffold.type_label(2), "multiple choice")
        self.assertEqual(scaffold.type_label(99), "type 99")


class TestTomlEscape(unittest.TestCase):
    def test_escapes_quotes_backslashes_newlines(self):
        self.assertEqual(scaffold.toml_escape('a"b\\c'), 'a\\"b\\\\c')
        self.assertEqual(scaffold.toml_escape("a\nb"), "a b")


class TestStubMode(unittest.TestCase):
    def setUp(self):
        self.out = scaffold.render_scaffold(spec("f3-viewform.html"))

    def test_has_exact_match_text(self):
        self.assertIn('match = ["What is your full name?"]', self.out)
        self.assertIn('match = ["Which city?"]', self.out)

    def test_blank_values(self):
        self.assertIn('value = ""', self.out)

    def test_choice_options_in_comment(self):
        self.assertIn("Bangkok, Chiang Mai, Phuket", self.out)

    def test_required_flag_shown(self):
        self.assertIn("required", self.out)
        self.assertIn("optional", self.out)


class TestBlockers(unittest.TestCase):
    def test_blocker_commented_out(self):
        out = scaffold.render_scaffold(spec("f4-viewform.html"))
        self.assertIn("# BLOCKER", out)
        self.assertIn("Upload your entry", out)
        # the blocker must not become a live [[answer]] with an entry to fill
        self.assertNotIn('match = ["Upload your entry"]', out)


class TestFilledMode(unittest.TestCase):
    def test_uses_values_by_entry_id(self):
        s = spec("f3-viewform.html")
        out = scaffold.render_scaffold(s, values={"111": "Jane Doe", "221": "Bangkok"})
        self.assertIn('value = "Jane Doe"', out)
        self.assertIn('value = "Bangkok"', out)
        # a question with no provided value is skipped in filled mode
        self.assertNotIn("Tell us about yourself", out)


class TestRefuseExisting(unittest.TestCase):
    def test_refuses_nonempty_without_force(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "answers.toml")
            Path(p).write_text("x", encoding="utf-8")
            self.assertTrue(scaffold.refuse_existing(p, force=False))
            self.assertFalse(scaffold.refuse_existing(p, force=True))

    def test_allows_missing_or_empty(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, "nope.toml")
            self.assertFalse(scaffold.refuse_existing(missing, force=False))
            empty = os.path.join(d, "empty.toml")
            Path(empty).write_text("", encoding="utf-8")
            self.assertFalse(scaffold.refuse_existing(empty, force=False))


if __name__ == "__main__":
    unittest.main()
