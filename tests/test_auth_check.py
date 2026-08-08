import sys
import unittest
from pathlib import Path
import importlib

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
auth_check = importlib.import_module('auth-check')  # noqa: E402

from fastform.fire import ExitCode  # noqa: E402


class TestAuthCheck(unittest.TestCase):
    def test_reports_signed_in(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.verify_stored", return_value=(True, "a@b.com")), \
             contextlib.redirect_stdout(buf):
            code = auth_check.main([])
        self.assertEqual(code, 0)
        self.assertIn("a@b.com", buf.getvalue())

    def test_reports_signed_out(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.verify_stored", return_value=(False, None)), \
             contextlib.redirect_stdout(buf):
            code = auth_check.main([])
        self.assertEqual(code, int(ExitCode.AUTH))
