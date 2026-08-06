import unittest
from pathlib import Path

from fastform.classify import Outcome, classify

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class TestClassifyRealFixtures(unittest.TestCase):
    """Ground truth: bodies captured from real submissions to F1.

    resp-success.bin is the case an earlier classifier got wrong (reported
    REJECTED on a recorded submission), so it is the most important row here.
    """

    def test_success_is_recorded(self):
        body = (FIXTURES / "resp-success.bin").read_bytes()
        self.assertEqual(classify(200, None, body), Outcome.RECORDED)

    def test_rejected_is_rejected(self):
        body = (FIXTURES / "resp-rejected.bin").read_bytes()
        self.assertEqual(classify(400, None, body), Outcome.REJECTED)

    def test_closed_landing_page_is_closed(self):
        body = (FIXTURES / "resp-closed.bin").read_bytes()
        self.assertEqual(classify(200, None, body), Outcome.CLOSED)


class TestClassifyRedirects(unittest.TestCase):
    def test_302_to_closedform_is_closed(self):
        self.assertEqual(
            classify(302, "https://docs.google.com/forms/u/0/d/e/X/closedform", b""),
            Outcome.CLOSED,
        )

    def test_302_to_accounts_is_auth_fail(self):
        self.assertEqual(
            classify(302, "https://accounts.google.com/ServiceLogin", b""),
            Outcome.AUTH_FAIL,
        )

    def test_other_redirect_is_unknown(self):
        self.assertEqual(
            classify(302, "https://docs.google.com/forms/d/e/X/viewform", b""),
            Outcome.UNKNOWN,
        )


class TestClassifyStructural(unittest.TestCase):
    def test_signed_out_200_is_auth_fail_not_rejected(self):
        # A signed-out sign-in-required form is served as 200 with the whole
        # form. Without the sign-in check this reaches the form-element branch
        # and reports REJECTED, sending the operator after a phantom payload bug.
        body = (
            b'<div data-sign-in-to-continue="true"></div>'
            b"<script>var FB_PUBLIC_LOAD_DATA_ = [];</script>"
            b'<form action="https://docs.google.com/forms/d/e/X/formResponse">'
        )
        self.assertEqual(classify(200, None, body), Outcome.AUTH_FAIL)

    def test_form_element_on_200_is_rejected(self):
        body = b'<form action="https://docs.google.com/forms/d/e/X/formResponse">'
        self.assertEqual(classify(200, None, body), Outcome.REJECTED)

    def test_terminal_page_without_markers_is_unknown(self):
        # No form, but no recorded marker either: never guess RECORDED.
        self.assertEqual(classify(200, None, b"<html>something else</html>"), Outcome.UNKNOWN)

    def test_server_error_is_unknown(self):
        self.assertEqual(classify(500, None, b"oops"), Outcome.UNKNOWN)

    def test_empty_body_is_unknown(self):
        self.assertEqual(classify(200, None, b""), Outcome.UNKNOWN)


if __name__ == "__main__":
    unittest.main()
