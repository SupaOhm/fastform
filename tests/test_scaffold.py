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


class TestFillInteractively(unittest.TestCase):
    def _questions(self):
        return spec("f3-viewform.html").questions

    def test_freetext_and_valid_choice(self):
        # Answers in question order; 'Bangkok' is a valid city option.
        answers = iter([
            "Jane Doe",      # full name (required short)
            "hi there",      # tell us about yourself (optional paragraph)
            "Bangkok",       # which city (required multiple choice)
            "Medium",        # pick your sizes (optional checkboxes)
            "Design",        # choose a department (required dropdown)
            "4",             # rate confidence (required linear scale, options 1-5)
            "2026-08-06",    # preferred date (optional)
            "17:59",         # preferred time (optional)
        ])
        values = scaffold.fill_interactively(
            self._questions(), input_fn=lambda _p: next(answers), print_fn=lambda *_: None
        )
        self.assertEqual(values["111"], "Jane Doe")
        self.assertEqual(values["221"], "Bangkok")
        self.assertEqual(values["223"], "Design")

    def test_invalid_choice_reprompts(self):
        # 'Tokyo' is not a city option -> re-ask; then 'Phuket' is accepted.
        answers = iter([
            "Jane Doe", "", "Tokyo", "Phuket", "", "Small", "3", "", "",
        ])
        printed = []
        values = scaffold.fill_interactively(
            [q for q in self._questions() if q.entry_id in ("111", "221")],
            input_fn=lambda _p: next(answers),
            print_fn=printed.append,
        )
        self.assertEqual(values["221"], "Phuket")
        self.assertTrue(any("not one of" in m for m in printed))

    def test_empty_required_reprompts_optional_skipped(self):
        # full name (required) empty then filled; paragraph (optional) empty skipped.
        answers = iter(["", "Finally", ""])
        qs = [q for q in self._questions() if q.entry_id in ("111", "112")]
        printed = []
        values = scaffold.fill_interactively(
            qs, input_fn=lambda _p: next(answers), print_fn=printed.append
        )
        self.assertEqual(values["111"], "Finally")
        self.assertNotIn("112", values)  # optional left blank -> not written

    def test_blocker_skipped_with_notice(self):
        qs = spec("f4-viewform.html").questions  # has a file-upload blocker (413)
        answers = iter(["123", "a@b.com"])
        printed = []
        values = scaffold.fill_interactively(
            qs, input_fn=lambda _p: next(answers), print_fn=printed.append
        )
        self.assertNotIn("413", values)
        self.assertTrue(any("skipped" in m for m in printed))


import contextlib  # noqa: E402
import io  # noqa: E402

from fastform.fire import ExitCode  # noqa: E402


class TestCli(unittest.TestCase):
    def test_help_lists_flags(self):
        buf = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(buf):
            scaffold.main(["--help"])
        out = buf.getvalue()
        for flag in ("--url", "--profile", "--out", "--interactive", "--force"):
            self.assertIn(flag, out)

    def test_refuses_existing_before_network(self):
        # A non-empty --out without --force must exit CONFIG and touch no network.
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "answers.toml")
            Path(p).write_text("existing", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = scaffold.main(["-u", "https://x/viewform", "-o", p])
            self.assertEqual(code, int(ExitCode.CONFIG))
            self.assertIn("--force", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
