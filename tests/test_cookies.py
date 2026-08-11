import sqlite3
import subprocess
import tempfile
import unittest
import unittest.mock as m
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


class TestDeriveKey(unittest.TestCase):
    def test_key_is_16_bytes(self):
        self.assertEqual(len(cookies.derive_key("abc")), 16)

    def test_deterministic(self):
        self.assertEqual(cookies.derive_key("abc"), cookies.derive_key("abc"))

    def test_differs_per_secret(self):
        self.assertNotEqual(cookies.derive_key("abc"), cookies.derive_key("abd"))


class TestDecryptValue(unittest.TestCase):
    """Round-trip against openssl so the test proves the real cipher path."""

    KEY = cookies.derive_key("test-secret")

    def _encrypt(self, plaintext: bytes) -> bytes:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc", "-K", self.KEY.hex(),
             "-iv", (b" " * 16).hex()],
            input=plaintext, capture_output=True, check=True,
        )
        return b"v10" + proc.stdout

    def test_round_trip(self):
        blob = self._encrypt(b"SID=hello-world")
        self.assertEqual(cookies.decrypt_value(blob, self.KEY), "SID=hello-world")

    def test_unencrypted_blob_returns_none(self):
        self.assertIsNone(cookies.decrypt_value(b"plaintext", self.KEY))

    def test_empty_blob_returns_none(self):
        self.assertIsNone(cookies.decrypt_value(b"", self.KEY))

    def test_wrong_key_does_not_raise(self):
        blob = self._encrypt(b"SID=hello-world")
        other = cookies.derive_key("different")
        result = cookies.decrypt_value(blob, other)
        self.assertNotEqual(result, "SID=hello-world")


class TestListProfiles(unittest.TestCase):
    def _profile_dir(self, name, rows):
        root = Path(tempfile.mkdtemp())
        prof = root / name
        prof.mkdir()
        con = sqlite3.connect(prof / "Cookies")
        con.execute(
            "CREATE TABLE cookies (host_key TEXT, name TEXT, encrypted_value BLOB)"
        )
        con.executemany("INSERT INTO cookies VALUES (?,?,?)", rows)
        con.commit()
        con.close()
        return root

    def test_counts_google_cookies(self):
        root = self._profile_dir(
            "Profile 1",
            [(".google.com", "SID", b"v10x"), ("example.com", "other", b"v10y")],
        )
        profiles = cookies.list_profiles(root)
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0].name, "Profile 1")
        self.assertEqual(profiles[0].google_cookies, 1)

    def test_skips_profiles_without_a_cookie_db(self):
        root = Path(tempfile.mkdtemp())
        (root / "Profile 9").mkdir()
        self.assertEqual(cookies.list_profiles(root), [])

    def test_missing_root_returns_empty(self):
        self.assertEqual(
            cookies.list_profiles(Path(tempfile.mkdtemp()) / "nope"), []
        )


class TestDecryptDomainHashPrefix(unittest.TestCase):
    """Newer Chrome prefixes the plaintext with 32 bytes of domain hash.

    The reviewer flagged this branch as untested. A wrong strip corrupts every
    cookie value while still looking plausible, so it is worth a real round-trip.
    """

    KEY = cookies.derive_key("hash-prefix-secret")

    def _encrypt(self, plaintext: bytes) -> bytes:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc", "-K", self.KEY.hex(),
             "-iv", (b" " * 16).hex()],
            input=plaintext, capture_output=True, check=True,
        )
        return b"v10" + proc.stdout

    def test_32_byte_binary_prefix_is_stripped(self):
        # A real domain hash is 32 non-printable bytes ahead of the value.
        prefix = bytes(range(32))
        blob = self._encrypt(prefix + b"SID=value-after-hash")
        self.assertEqual(
            cookies.decrypt_value(blob, self.KEY), "SID=value-after-hash"
        )

    def test_short_printable_value_is_not_mistaken_for_a_prefix(self):
        # A value under 32 bytes must survive intact — no prefix to strip.
        blob = self._encrypt(b"SID=short")
        self.assertEqual(cookies.decrypt_value(blob, self.KEY), "SID=short")


class TestLiveConfig(unittest.TestCase):
    # Compare .parts, not a substring of str(): these call _live_config with an
    # explicit platform, so the check runs on every OS in CI, and pathlib joins
    # with the *host* separator — "Google/Chrome" is absent from a WindowsPath.

    def test_macos_config(self):
        cfg = cookies._live_config("darwin")
        self.assertEqual(cfg.iterations, 1003)
        self.assertEqual(cfg.chrome_root.parts[-2:], ("Google", "Chrome"))

    def test_linux_config(self):
        cfg = cookies._live_config("linux")
        self.assertEqual(cfg.iterations, 1)
        self.assertEqual(cfg.chrome_root.parts[-2:], (".config", "google-chrome"))

    def test_windows_live_unsupported(self):
        with self.assertRaises(cookies.LiveUnsupported):
            cookies._live_config("win32")

    def test_derive_key_takes_iterations(self):
        k1003 = cookies.derive_key("secret", 1003)
        k1 = cookies.derive_key("secret", 1)
        self.assertEqual(len(k1003), 16)
        self.assertNotEqual(k1003, k1)


class TestLinuxSecret(unittest.TestCase):
    def test_uses_secret_tool_output(self):
        class P: returncode = 0; stdout = "keyring-pass\n"; stderr = ""
        got = cookies._linux_secret(run=lambda *a, **k: P())
        self.assertEqual(got, "keyring-pass")

    def test_falls_back_to_peanuts(self):
        class P: returncode = 1; stdout = ""; stderr = "no such item"
        got = cookies._linux_secret(run=lambda *a, **k: P())
        self.assertEqual(got, "peanuts")

    def test_missing_binary_falls_back_to_peanuts(self):
        def boom(*a, **k):
            raise FileNotFoundError()
        got = cookies._linux_secret(run=boom)
        self.assertEqual(got, "peanuts")

    def test_hung_binary_falls_back_to_peanuts(self):
        def boom(*a, **k):
            raise subprocess.TimeoutExpired(cmd="secret-tool", timeout=30)
        got = cookies._linux_secret(run=boom)
        self.assertEqual(got, "peanuts")


class TestCookieHeaderRequiresProfile(unittest.TestCase):
    def test_profile_is_a_required_positional_argument(self):
        with self.assertRaises(TypeError):
            cookies.cookie_header_from_chrome()  # noqa - intentionally missing arg

    def test_unknown_profile_raises_chrome_cookie_error(self):
        real = cookies.list_profiles

        def fake(root=None):
            return [cookies.ChromeProfile("Profile 1", Path("/x"), 5)]

        cookies.list_profiles = fake
        try:
            with self.assertRaises(cookies.ChromeCookieError):
                cookies.cookie_header_from_chrome("Profile 99")
        finally:
            cookies.list_profiles = real


class TestStoredBackend(unittest.TestCase):
    def test_missing_file_raises(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"
            with self.assertRaises(cookies.StoredCredentialMissing):
                cookies.stored_header(p)

    def test_empty_file_raises(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"; p.write_text("  ", encoding="utf-8")
            with self.assertRaises(cookies.StoredCredentialMissing):
                cookies.stored_header(p)

    def test_returns_pasted_header(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"
            p.write_text("SID=abc; __Secure-1PSIDTS=old", encoding="utf-8")
            self.assertEqual(cookies.stored_header(p), "SID=abc; __Secure-1PSIDTS=old")


class TestAcquireDispatch(unittest.TestCase):
    def test_live_no_profile_raises_noprofile(self):
        with self.assertRaises(cookies.NoProfile):
            cookies.acquire_cookie_header(None, method="live", platform="darwin")

    def test_explicit_live_on_windows_raises_unsupported(self):
        with self.assertRaises(cookies.LiveUnsupported):
            cookies.acquire_cookie_header("Default", method="live", platform="win32")

    def test_windows_unset_defaults_to_stored(self):
        # No method set + Windows -> stored automatically (no profile.toml edit).
        import tempfile, unittest.mock as m
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"; p.write_text("SID=x", encoding="utf-8")
            with m.patch.object(cookies, "DEFAULT_PATH", p), \
                 m.patch.object(cookies, "load_auth_method", return_value=""):
                got = cookies.acquire_cookie_header(None, platform="win32")
        self.assertEqual(got, "SID=x")

    def test_macos_unset_defaults_to_live(self):
        # No method set + macOS + no profile -> live path -> NoProfile.
        import unittest.mock as m
        with m.patch.object(cookies, "load_auth_method", return_value=""):
            with self.assertRaises(cookies.NoProfile):
                cookies.acquire_cookie_header(None, platform="darwin")

    def test_stored_ignores_profile(self):
        import tempfile, unittest.mock as m
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cookies.txt"; p.write_text("SID=x", encoding="utf-8")
            with m.patch.object(cookies, "DEFAULT_PATH", p):
                got = cookies.acquire_cookie_header(
                    None, method="stored", platform="darwin")
        self.assertEqual(got, "SID=x")

    def test_load_auth_method_default_empty(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(cookies.load_auth_method(Path(d) / "nope.toml"), "")

    def test_load_auth_method_reads_stored(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "profile.toml"
            p.write_text('[auth]\nmethod = "stored"\n', encoding="utf-8")
            self.assertEqual(cookies.load_auth_method(p), "stored")

    def test_load_auth_method_bare_auth_key_degrades_to_empty(self):
        # `auth = "live"` is valid TOML but the wrong shape (not a [auth] table).
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "profile.toml"
            p.write_text('auth = "live"\n', encoding="utf-8")
            self.assertEqual(cookies.load_auth_method(p), "")


class TestResolveAccounts(unittest.TestCase):
    def test_unsupported_os_returns_empty_list(self):
        with patch.object(
            cookies, "_live_config", side_effect=cookies.LiveUnsupported("x")
        ):
            self.assertEqual(cookies.resolve_accounts(), [])


class TestCookieHeaderFromChrome(unittest.TestCase):
    """Wrong-account canary: the assembled header must come from the requested
    profile and no other. Real openssl round-trip (same dependency the existing
    decrypt tests use), temp sqlite Cookies DBs, no real Chrome, no network."""

    SECRET = "known-secret"
    ITERS = 1  # single iteration for speed; must match what the test encrypts with

    def _key(self):
        return cookies.derive_key(self.SECRET, self.ITERS)

    def _encrypt(self, plaintext: bytes) -> bytes:
        proc = subprocess.run(
            ["openssl", "enc", "-aes-128-cbc", "-K", self._key().hex(),
             "-iv", (b" " * 16).hex()],
            input=plaintext, capture_output=True, check=True,
        )
        return b"v10" + proc.stdout

    def _write_profile(self, root, name, rows):
        # rows: list of (cookie_name_str, plaintext_value_bytes)
        prof = root / name
        prof.mkdir()
        con = sqlite3.connect(prof / "Cookies")
        con.execute(
            "CREATE TABLE cookies (host_key TEXT, name TEXT, encrypted_value BLOB)"
        )
        con.executemany(
            "INSERT INTO cookies VALUES (?,?,?)",
            [(".google.com", n, self._encrypt(v)) for n, v in rows],
        )
        con.commit()
        con.close()

    def test_header_comes_from_the_named_profile_not_another(self):
        root = Path(tempfile.mkdtemp())
        # Profile A has MORE cookies, so it sorts first — but we ask for B.
        self._write_profile(root, "Profile A",
                            [("SID", b"alice-value"), ("HSID", b"a1"), ("SSID", b"a2")])
        self._write_profile(root, "Profile B",
                            [("SID", b"bob-value"), ("HSID", b"b1")])
        cfg = cookies.LiveConfig(chrome_root=root, iterations=self.ITERS,
                                 secret_fn=lambda: self.SECRET)
        header = cookies.cookie_header_from_chrome("Profile B", cfg)
        self.assertIn("SID=bob-value", header)
        self.assertNotIn("alice-value", header)


class TestDecryptProfileJar(unittest.TestCase):
    """Jar-assembly logic in isolation: decrypt_value is stubbed, so no openssl.
    Proves first-wins dedup and the empty-jar guard deterministically."""

    def test_first_value_wins_on_duplicate_name(self):
        prof = cookies.ChromeProfile("Profile 1", Path("/unused"), 3)
        rows = [("SID", b"blob1"), ("SID", b"blob2"), ("HSID", b"blobh")]
        mapping = {b"blob1": "first", b"blob2": "second", b"blobh": "h"}
        cfg = cookies.LiveConfig(Path("/x"), 1, lambda: "s")
        with m.patch("fastform.cookies._read_cookies", return_value=rows), \
             m.patch("fastform.cookies.decrypt_value",
                     side_effect=lambda blob, key: mapping[blob]):
            header = cookies._decrypt_profile(prof, cfg)
        self.assertIn("SID=first", header)
        self.assertNotIn("second", header)
        self.assertIn("HSID=h", header)

    def test_empty_jar_raises(self):
        prof = cookies.ChromeProfile("Profile 1", Path("/unused"), 1)
        cfg = cookies.LiveConfig(Path("/x"), 1, lambda: "s")
        with m.patch("fastform.cookies._read_cookies", return_value=[("SID", b"junk")]), \
             m.patch("fastform.cookies.decrypt_value", return_value=None):
            with self.assertRaises(cookies.ChromeCookieError):
                cookies._decrypt_profile(prof, cfg)


class TestKeychainSecret(unittest.TestCase):
    """Not part of H2's wrong-account risk (it fails loud/closed before any
    decryption), but the audit asks for its failure path. Patch subprocess.run
    — no real Keychain access."""

    def test_nonzero_return_raises(self):
        class P:
            returncode = 1
            stdout = ""
            stderr = "user denied"
        with m.patch("fastform.cookies.subprocess.run", return_value=P()):
            with self.assertRaises(cookies.ChromeCookieError):
                cookies.keychain_secret()

    def test_success_returns_trimmed_secret(self):
        class P:
            returncode = 0
            stdout = "the-secret\n"
            stderr = ""
        with m.patch("fastform.cookies.subprocess.run", return_value=P()):
            self.assertEqual(cookies.keychain_secret(), "the-secret")


if __name__ == "__main__":
    unittest.main()
