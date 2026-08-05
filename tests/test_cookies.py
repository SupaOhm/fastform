import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
