import tempfile
import unittest
from pathlib import Path

from fastform import cookies, fire
from fastform.fire import ExitCode, decide_exit, load_profile
from fastform.classify import Outcome


class TestDecideExit(unittest.TestCase):
    def test_recorded_is_success(self):
        self.assertEqual(decide_exit(Outcome.RECORDED), ExitCode.OK)

    def test_already_responded_is_success(self):
        self.assertEqual(decide_exit(Outcome.ALREADY_RESPONDED), ExitCode.OK)

    def test_rejected_is_payload_error(self):
        self.assertEqual(decide_exit(Outcome.REJECTED), ExitCode.REJECTED)

    def test_closed_is_its_own_code(self):
        self.assertEqual(decide_exit(Outcome.CLOSED), ExitCode.CLOSED)

    def test_auth_fail_is_its_own_code(self):
        self.assertEqual(decide_exit(Outcome.AUTH_FAIL), ExitCode.AUTH)

    def test_unknown_is_undetermined(self):
        self.assertEqual(decide_exit(Outcome.UNKNOWN), ExitCode.UNDETERMINED)

    def test_every_outcome_maps(self):
        # No outcome may fall through decide_exit and KeyError at fire time.
        for outcome in Outcome:
            self.assertIsInstance(decide_exit(outcome), ExitCode)


class TestLoadProfile(unittest.TestCase):
    def _write(self, text):
        p = Path(tempfile.mkdtemp()) / "profile.toml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_reads_the_profile(self):
        p = self._write('[chrome]\nprofile = "Profile 1"\n')
        self.assertEqual(load_profile(p), "Profile 1")

    def test_unset_profile_is_none(self):
        p = self._write("[chrome]\n# profile =\n")
        self.assertIsNone(load_profile(p))

    def test_empty_string_is_none(self):
        p = self._write('[chrome]\nprofile = ""\n')
        self.assertIsNone(load_profile(p))

    def test_missing_chrome_table_is_none(self):
        p = self._write("[other]\nx = 1\n")
        self.assertIsNone(load_profile(p))

    def test_missing_file_is_none(self):
        self.assertIsNone(load_profile(Path(tempfile.mkdtemp()) / "nope.toml"))


class TestFireAuthPreamble(unittest.TestCase):
    def test_stored_missing_exits_config(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.acquire_cookie_header",
                     side_effect=cookies.StoredCredentialMissing("paste a header")), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", "https://docs.google.com/forms/d/e/ID/viewform"])
        self.assertEqual(code, int(fire.ExitCode.CONFIG))
        self.assertIn("paste", buf.getvalue())

    def test_auth_expired_exits_auth(self):
        import io, contextlib, unittest.mock as m
        buf = io.StringIO()
        with m.patch("fastform.cookies.acquire_cookie_header",
                     side_effect=cookies.AuthExpired("re-capture")), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", "https://docs.google.com/forms/d/e/ID/viewform"])
        self.assertEqual(code, int(fire.ExitCode.AUTH))


if __name__ == "__main__":
    unittest.main()
