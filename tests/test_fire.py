import tempfile
import unittest
from pathlib import Path

from fastform import cookies, fire
from fastform.fire import ExitCode, decide_exit, load_profile
from fastform.classify import Outcome

import contextlib
import io
import sys
import unittest.mock as m

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import FakeConnection, resp, LITERAL_BANK  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
URL = "https://docs.google.com/forms/d/e/TESTID/viewform"


def _f(name):
    return (FIXTURES / name).read_bytes()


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
        buf = io.StringIO()
        with m.patch("fastform.cookies.acquire_cookie_header",
                     side_effect=cookies.StoredCredentialMissing("paste a header")), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", "https://docs.google.com/forms/d/e/ID/viewform"])
        self.assertEqual(code, int(fire.ExitCode.CONFIG))
        self.assertIn("paste", buf.getvalue())

    def test_auth_expired_exits_auth(self):
        buf = io.StringIO()
        with m.patch("fastform.cookies.acquire_cookie_header",
                     side_effect=cookies.AuthExpired("re-capture")), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", "https://docs.google.com/forms/d/e/ID/viewform"])
        self.assertEqual(code, int(fire.ExitCode.AUTH))


class TestFireControlFlow(unittest.TestCase):
    """Drive the real fire.main() through every branch with a FakeConnection.
    Asserts the ordered call log (stronger than a send counter) and exit code.
    No socket, no Chrome store, no browser: WarmConnection, match.load_bank and
    cookies.acquire_cookie_header are patched, and --no-browser is passed."""

    def _run(self, fake, extra_args=()):
        # Every case here passes --no-browser, so open_in_browser must never
        # fire; asserting that here is what would catch the
        # `if not args.no_browser:` guard being removed from fire.py (it was,
        # in review, and the suite stayed green while spawning real browser
        # subprocesses — this assertion is the fix for that gap).
        with m.patch("fastform.fire.WarmConnection", return_value=fake), \
             m.patch("fastform.match.load_bank", return_value=LITERAL_BANK), \
             m.patch("fastform.cookies.acquire_cookie_header", return_value="SID=test"), \
             m.patch("fastform.fire.open_in_browser") as browser, \
             contextlib.redirect_stdout(io.StringIO()):
            code = fire.main(["-u", URL, "--no-browser", *extra_args])
        browser.assert_not_called()
        return code, fake.calls

    # --- happy paths: exactly one send, outcome routed through real classify ---
    def test_recorded_sends_once_and_exits_ok(self):
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(200, body=_f("resp-success.bin")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.OK))
        self.assertEqual(calls, ["connect", "get", "send", "close"])

    def test_rejected_sends_once_and_exits_rejected(self):
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(400, body=_f("resp-rejected.bin")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.REJECTED))
        self.assertEqual(calls, ["connect", "get", "send", "close"])

    def test_closed_response_sends_once_and_exits_closed(self):
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(200, body=_f("resp-closed.bin")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.CLOSED))
        self.assertEqual(calls, ["connect", "get", "send", "close"])

    # --- pre-send early returns: ZERO sends ---
    def test_signed_out_does_not_send(self):
        fake = FakeConnection(get=resp(200, body=b'<div data-sign-in-to-continue="true"></div>'))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.AUTH))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_not_parseable_does_not_send(self):
        fake = FakeConnection(get=resp(200, body=b"<html>closed</html>"))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.NOT_PARSEABLE))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_blockers_do_not_send(self):
        # f4 has a file-upload question -> filled.blockers -> return before send.
        # --force neutralizes the gaps arm (filled.gaps and not args.force), so
        # GAPS can only come from the blockers arm here — without --force, f4's
        # unmatched required questions alone would produce the same exit code
        # and this test would pass even if the blockers guard were deleted.
        fake = FakeConnection(get=resp(200, body=_f("f4-viewform.html")))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.GAPS))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_gaps_without_force_do_not_send(self):
        # f3 required questions unmatched by LITERAL_BANK, no --force -> GAPS.
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.GAPS))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_missing_token_does_not_send(self):
        # Parseable (zero questions) but no token/tag hidden inputs -> MissingToken.
        body = b"<script>var FB_PUBLIC_LOAD_DATA_ = [null,[null,[]]];</script>"
        fake = FakeConnection(get=resp(200, body=body))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.NOT_PARSEABLE))
        self.assertEqual(calls, ["connect", "get", "close"])

    # --- socket failures: the duplicate-submission guards ---
    def test_connect_failure_is_undetermined_zero_sends(self):
        fake = FakeConnection(connect=OSError("no route"))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.UNDETERMINED))
        self.assertEqual(calls, ["connect", "close"])

    def test_get_failure_is_undetermined_zero_sends(self):
        fake = FakeConnection(get=OSError("reset"))
        code, calls = self._run(fake)
        self.assertEqual(code, int(ExitCode.UNDETERMINED))
        self.assertEqual(calls, ["connect", "get", "close"])

    def test_send_failure_is_undetermined_and_never_resends(self):
        # THE load-bearing test: the send is issued exactly once; a lost reply
        # must NOT trigger a resend. If someone wraps conn.send in a retry loop,
        # this call log grows a second "send" and this test fails.
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=OSError("timeout"))
        code, calls = self._run(fake, ["--force"])
        self.assertEqual(code, int(ExitCode.UNDETERMINED))
        self.assertEqual(calls, ["connect", "get", "send", "close"])
        self.assertEqual(calls.count("send"), 1)

    def test_no_browser_omitted_opens_the_browser(self):
        # Does not use _run (which always passes --no-browser and asserts
        # open_in_browser was NOT called). This is the counterpart: omit the
        # flag on a happy path and assert the real call site — fire.py calls
        # open_in_browser(args.url), leaving `platform` at its default binding
        # — actually fires, with the resolved URL.
        fake = FakeConnection(get=resp(200, body=_f("f3-viewform.html")),
                              send=resp(200, body=_f("resp-success.bin")))
        with m.patch("fastform.fire.WarmConnection", return_value=fake), \
             m.patch("fastform.match.load_bank", return_value=LITERAL_BANK), \
             m.patch("fastform.cookies.acquire_cookie_header", return_value="SID=test"), \
             m.patch("fastform.fire.open_in_browser") as browser, \
             contextlib.redirect_stdout(io.StringIO()):
            code = fire.main(["-u", URL, "--force"])
        self.assertEqual(code, int(ExitCode.OK))
        browser.assert_called_once_with(URL)


class TestFirePreambleExits(unittest.TestCase):
    """M2: the cookie-acquisition preamble branches return the right exit code
    and never construct a connection."""

    def _run_raising(self, exc, accounts=()):
        buf = io.StringIO()
        with m.patch("fastform.fire.WarmConnection") as WC, \
             m.patch("fastform.cookies.acquire_cookie_header", side_effect=exc), \
             m.patch("fastform.cookies.resolve_accounts", return_value=list(accounts)), \
             contextlib.redirect_stdout(buf):
            code = fire.main(["-u", URL, "--no-browser"])
        return code, WC, buf

    def test_no_profile_exits_config_without_connecting(self):
        # A small, real account list so the listing loop (and its nested
        # except cookies.ChromeCookieError) actually runs, not just the []
        # early-exit case.
        accounts = [
            (cookies.ChromeProfile("Profile 1", Path("/tmp/Profile 1"), 42), "a@example.com"),
            (cookies.ChromeProfile("Profile 2", Path("/tmp/Profile 2"), 7), None),
        ]
        code, WC, buf = self._run_raising(cookies.NoProfile("no profile"), accounts=accounts)
        self.assertEqual(code, int(ExitCode.CONFIG))
        WC.assert_not_called()
        self.assertIn("Profile 1", buf.getvalue())

    def test_live_unsupported_exits_config_without_connecting(self):
        code, WC, _buf = self._run_raising(cookies.LiveUnsupported("windows"))
        self.assertEqual(code, int(ExitCode.CONFIG))
        WC.assert_not_called()

    def test_generic_cookie_error_exits_config_without_connecting(self):
        code, WC, _buf = self._run_raising(cookies.ChromeCookieError("boom"))
        self.assertEqual(code, int(ExitCode.CONFIG))
        WC.assert_not_called()


class TestOpenInBrowser(unittest.TestCase):
    def test_macos_uses_open(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="darwin")
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0], ["open", "https://x"])

    def test_linux_uses_xdg_open(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="linux")
        self.assertEqual(popen.call_args.args[0], ["xdg-open", "https://x"])

    def test_windows_uses_startfile(self):
        with m.patch.object(fire.os, "startfile", create=True) as sf, \
             m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="win32")
        sf.assert_called_once_with("https://x")
        popen.assert_not_called()   # Windows must not go through the shell

    def test_windows_startfile_failure_is_swallowed(self):
        with m.patch.object(fire.os, "startfile", create=True, side_effect=OSError("nope")):
            fire.open_in_browser("https://x", platform="win32")  # must not raise

    def test_unknown_platform_opens_nothing(self):
        with m.patch("fastform.fire.subprocess.Popen") as popen:
            fire.open_in_browser("https://x", platform="sunos5")
        popen.assert_not_called()

    def test_missing_launcher_is_swallowed(self):
        with m.patch("fastform.fire.subprocess.Popen", side_effect=FileNotFoundError()):
            fire.open_in_browser("https://x", platform="linux")  # must not raise


if __name__ == "__main__":
    unittest.main()
