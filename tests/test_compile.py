import unittest
import urllib.parse

from fastform import compile as compile_mod
from fastform.match import FilledForm
from fastform.parse import FormSpec


def spec(pages=1, hidden=None):
    return FormSpec(
        form_id="ABC", action_path="/forms/d/e/ABC/formResponse",
        page_count=pages, questions=[],
        hidden=hidden if hidden is not None else {"token": "TOK", "tag": "TAG"},
    )


class TestNewFbzx(unittest.TestCase):
    def test_is_a_signed_integer_string(self):
        value = compile_mod.new_fbzx()
        int(value)

    def test_differs_between_calls(self):
        self.assertNotEqual(compile_mod.new_fbzx(), compile_mod.new_fbzx())


class TestBuild(unittest.TestCase):
    def _fields(self, blob):
        return dict(urllib.parse.parse_qsl(blob.body))

    def test_entry_pairs_are_prefixed(self):
        filled = FilledForm(pairs=[("123", "Alice")])
        blob = compile_mod.build(spec(), filled, "SID=x", fbzx="-1")
        self.assertEqual(self._fields(blob)["entry.123"], "Alice")

    def test_includes_fvv_and_timestamp(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        fields = self._fields(blob)
        self.assertEqual(fields["fvv"], "1")
        self.assertEqual(fields["submissionTimestamp"], "-1")

    def test_page_history_covers_every_section(self):
        blob = compile_mod.build(spec(pages=3), FilledForm(), "SID=x", fbzx="-1")
        self.assertEqual(self._fields(blob)["pageHistory"], "0,1,2")

    def test_cookie_and_content_type_headers(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=abc", fbzx="-1")
        self.assertEqual(blob.headers["Cookie"], "SID=abc")
        self.assertEqual(
            blob.headers["Content-Type"], "application/x-www-form-urlencoded"
        )

    def test_referer_points_at_the_viewform(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        self.assertEqual(
            blob.headers["Referer"],
            "https://docs.google.com/forms/d/e/ABC/viewform",
        )

    def test_unicode_values_survive_encoding(self):
        filled = FilledForm(pairs=[("1", "กรุงเทพ")])
        blob = compile_mod.build(spec(), filled, "SID=x", fbzx="-1")
        self.assertEqual(self._fields(blob)["entry.1"], "กรุงเทพ")

    def test_generates_fbzx_when_not_supplied(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x")
        int(self._fields(blob)["fbzx"])

    def test_content_length_matches_encoded_body(self):
        filled = FilledForm(pairs=[("1", "กรุงเทพ")])
        blob = compile_mod.build(spec(), filled, "SID=x", fbzx="-1")
        self.assertEqual(
            blob.headers["Content-Length"],
            str(len(blob.body.encode("utf-8"))),
        )

    def test_carries_token_and_tag_from_the_page(self):
        # Measured: dropping either gets the POST rejected with 400.
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        fields = self._fields(blob)
        self.assertEqual(fields["token"], "TOK")
        self.assertEqual(fields["tag"], "TAG")

    def test_missing_token_raises_rather_than_posting_garbage(self):
        with self.assertRaises(compile_mod.MissingToken):
            compile_mod.build(
                spec(hidden={"tag": "TAG"}), FilledForm(), "SID=x", fbzx="-1"
            )

    def test_missing_tag_raises(self):
        with self.assertRaises(compile_mod.MissingToken):
            compile_mod.build(
                spec(hidden={"token": "TOK"}), FilledForm(), "SID=x", fbzx="-1"
            )

    def test_email_included_when_supplied(self):
        blob = compile_mod.build(
            spec(), FilledForm(), "SID=x", email="a@b.test", fbzx="-1"
        )
        self.assertEqual(self._fields(blob)["emailAddress"], "a@b.test")

    def test_email_omitted_when_not_supplied(self):
        blob = compile_mod.build(spec(), FilledForm(), "SID=x", fbzx="-1")
        self.assertNotIn("emailAddress", self._fields(blob))

    def test_page_fbzx_preferred_over_generated(self):
        s = spec(hidden={"token": "TOK", "tag": "TAG", "fbzx": "42"})
        blob = compile_mod.build(s, FilledForm(), "SID=x")
        self.assertEqual(self._fields(blob)["fbzx"], "42")


if __name__ == "__main__":
    unittest.main()
