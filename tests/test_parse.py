import unittest
from pathlib import Path

from fastform import parse

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

F1_URL = "https://docs.google.com/forms/d/e/FAKEID123/viewform"


class TestFormIdFromUrl(unittest.TestCase):
    def test_extracts_published_id(self):
        self.assertEqual(
            parse.form_id_from_url(
                "https://docs.google.com/forms/d/e/1FAIpQLSabc/viewform?usp=sf_link"
            ),
            "1FAIpQLSabc",
        )

    def test_rejects_non_form_url(self):
        with self.assertRaises(ValueError):
            parse.form_id_from_url("https://example.com/hello")


class TestParseF1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (FIXTURES / "f1-viewform.html").read_bytes()
        cls.spec = parse.parse(html, F1_URL)

    def test_finds_three_questions(self):
        self.assertEqual(len(self.spec.questions), 3)

    def test_question_text_is_readable(self):
        texts = [q.text for q in self.spec.questions]
        self.assertIn("What is your full name?", texts)

    def test_entry_ids_are_numeric_strings(self):
        for q in self.spec.questions:
            self.assertTrue(q.entry_id.isdigit(), q.entry_id)

    def test_all_required(self):
        self.assertTrue(all(q.required for q in self.spec.questions))

    def test_single_page(self):
        self.assertEqual(self.spec.page_count, 1)
        self.assertEqual(self.spec.page_history, "0")

    def test_action_path(self):
        self.assertEqual(
            self.spec.action_path, "/forms/d/e/FAKEID123/formResponse"
        )

    def test_no_blockers(self):
        self.assertEqual(self.spec.blockers, [])

    def test_hidden_inputs_carry_token_and_tag(self):
        self.assertIn("token", self.spec.hidden)
        self.assertIn("tag", self.spec.hidden)
        self.assertTrue(self.spec.hidden["token"])

    def test_hidden_values_are_html_unescaped(self):
        # partialResponse holds JSON, so it contains quotes that the page
        # escapes as &quot;. Leaving them escaped 400s the POST.
        self.assertNotIn("&quot;", self.spec.hidden.get("partialResponse", ""))


class TestSignInDetection(unittest.TestCase):
    """Google Forms returns 200 for a signed-out sign-in-required form, with the
    question structure fully present. Only an attribute distinguishes the two."""

    SIGNED_OUT = b'<div data-sign-in-to-continue="true" data-user-email-address=""></div>'
    SIGNED_IN = b'<div data-user-email-address="someone@example.com"></div>'

    def test_detects_signed_out(self):
        self.assertTrue(parse.requires_sign_in(self.SIGNED_OUT))

    def test_detects_signed_in(self):
        self.assertFalse(parse.requires_sign_in(self.SIGNED_IN))

    def test_extracts_email_when_signed_in(self):
        self.assertEqual(
            parse.signed_in_email(self.SIGNED_IN), "someone@example.com"
        )

    def test_no_email_when_signed_out(self):
        self.assertIsNone(parse.signed_in_email(self.SIGNED_OUT))


class TestHiddenInputs(unittest.TestCase):
    def test_unescapes_values(self):
        html = b'<input type="hidden" name="x" value="a&quot;b&amp;c">'
        self.assertEqual(parse.hidden_inputs(html), {"x": 'a"b&c'})

    def test_ignores_non_hidden_inputs(self):
        html = b'<input type="text" name="visible" value="v">'
        self.assertEqual(parse.hidden_inputs(html), {})


class TestParseF3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (FIXTURES / "f3-viewform.html").read_bytes()
        cls.spec = parse.parse(html, F1_URL)

    def test_three_pages(self):
        self.assertEqual(self.spec.page_count, 3)
        self.assertEqual(self.spec.page_history, "0,1,2")

    def test_choice_options_captured(self):
        city = next(q for q in self.spec.questions if "city" in q.text.lower())
        self.assertIn("Bangkok", city.options)
        self.assertIn("Chiang Mai", city.options)

    def test_optional_question_detected(self):
        optional = [q for q in self.spec.questions if not q.required]
        self.assertTrue(optional, "expected at least one optional question")


class TestParseF4(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        html = (FIXTURES / "f4-viewform.html").read_bytes()
        cls.spec = parse.parse(html, F1_URL)

    def test_file_upload_is_a_blocker(self):
        self.assertEqual(len(self.spec.blockers), 1)
        self.assertEqual(self.spec.blockers[0].type, parse.TYPE_FILE_UPLOAD)


class TestParseFailures(unittest.TestCase):
    def test_missing_load_data_raises(self):
        with self.assertRaises(parse.NotParseable):
            parse.parse(b"<html>form is closed</html>", F1_URL)

    def test_structurally_short_item_raises_not_parseable(self):
        # item is [123, "t"] here -- far too short to unpack as
        # [id, title, description, type, entries, ...]. The blob itself is
        # present and well-formed, so this must not be confused with the
        # "no FB_PUBLIC_LOAD_DATA_" case; it's a distinct malformed-item case
        # that must still surface as NotParseable, not a bare IndexError.
        html = (
            b'<script>var FB_PUBLIC_LOAD_DATA_ = '
            b'[null, [null, [[123, "t"]]]];</script>'
        )
        with self.assertRaises(parse.NotParseable):
            parse.parse(html, F1_URL)


if __name__ == "__main__":
    unittest.main()
