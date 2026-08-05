import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastform import cookies


class TestLoad(unittest.TestCase):
    def _write(self, text):
        tmp = Path(tempfile.mkdtemp()) / "cookies.txt"
        tmp.write_text(text, encoding="utf-8")
        return tmp

    def test_returns_bare_value(self):
        path = self._write("SID=abc; HSID=def\n")
        self.assertEqual(cookies.load(path), "SID=abc; HSID=def")

    def test_strips_cookie_prefix(self):
        path = self._write("Cookie: SID=abc; HSID=def")
        self.assertEqual(cookies.load(path), "SID=abc; HSID=def")

    def test_strips_lowercase_prefix(self):
        path = self._write("cookie: SID=abc")
        self.assertEqual(cookies.load(path), "SID=abc")

    def test_empty_file_raises(self):
        path = self._write("   \n")
        with self.assertRaises(ValueError):
            cookies.load(path)

    def test_missing_file_raises(self):
        path = Path(tempfile.mkdtemp()) / "nope.txt"
        with self.assertRaises(FileNotFoundError):
            cookies.load(path)


def _fake_connection(status, location=None, body=b""):
    """Build a stand-in for http.client.HTTPSConnection's instance.

    Mimics the subset of the interface verify() touches: request(),
    getresponse() (returning an object with .status, .getheader(), and
    .read()), and close().
    """
    response = MagicMock()
    response.status = status
    response.getheader.side_effect = (
        lambda name, default=None: location if name == "Location" else default
    )
    response.read.return_value = body

    conn = MagicMock()
    conn.getresponse.return_value = response
    return conn


class TestVerify(unittest.TestCase):
    def _patch_connection(self, status, location=None, body=b""):
        """Patch http.client.HTTPSConnection as seen from fastform.cookies
        so verify() can never open a real socket, and return the fake
        connection instance it will receive.
        """
        conn = _fake_connection(status, location, body)
        patcher = patch(
            "fastform.cookies.http.client.HTTPSConnection", return_value=conn
        )
        self.addCleanup(patcher.stop)
        patcher.start()
        return conn

    def test_200_with_email_is_signed_in(self):
        self._patch_connection(200, body=b"Signed in as jane.doe@example.com today")
        signed_in, email = cookies.verify("SID=abc")
        self.assertTrue(signed_in)
        self.assertEqual(email, "jane.doe@example.com")

    def test_200_without_email_is_signed_in_with_none(self):
        self._patch_connection(200, body=b"<html>no email on this page</html>")
        signed_in, email = cookies.verify("SID=abc")
        self.assertTrue(signed_in)
        self.assertIsNone(email)

    def test_302_to_accounts_google_is_signed_out(self):
        self._patch_connection(
            302, location="https://accounts.google.com/ServiceLogin", body=b""
        )
        signed_in, email = cookies.verify("SID=abc")
        self.assertFalse(signed_in)
        self.assertIsNone(email)

    def test_302_to_other_location_is_also_signed_out(self):
        # verify() only special-cases redirects whose Location contains
        # accounts.google.com. A redirect anywhere else does not match that
        # branch, but it still isn't status 200, so it falls through to the
        # generic "status != 200" check and is reported as signed out --
        # not because the redirect target was actually inspected.
        self._patch_connection(
            302,
            location="https://docs.google.com/forms/u/0/somewhere-else",
            body=b"",
        )
        signed_in, email = cookies.verify("SID=abc")
        self.assertFalse(signed_in)
        self.assertIsNone(email)

    def test_non_200_non_redirect_status_is_signed_out(self):
        self._patch_connection(500, body=b"Internal Server Error")
        signed_in, email = cookies.verify("SID=abc")
        self.assertFalse(signed_in)
        self.assertIsNone(email)

    def test_connection_is_closed(self):
        conn = self._patch_connection(200, body=b"no email here")
        cookies.verify("SID=abc")
        conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
