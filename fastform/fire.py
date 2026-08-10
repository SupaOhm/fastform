"""Fetch a form, fill it, submit it once, and report what happened.

Deliberately single-shot: there is no retry path anywhere in this file. There
is no server-side duplicate protection (measured — no fbzx dedupe, limit-to-one
does not bind a direct POST), so the only safe number of sends is one and the
RECORDED stop is the sole safeguard against a duplicate row. Spec Phase 6
replaces this with measured retry discipline.
"""

import argparse
import os
import subprocess
import sys
import tomllib
import urllib.parse
from enum import IntEnum
from pathlib import Path

from fastform import compile as compile_mod
from fastform import classify as classify_mod
from fastform import cookies, match, parse, resolve
from fastform.transport import WarmConnection

PROFILE_CONFIG = Path(__file__).resolve().parent.parent / "config" / "profile.toml"


class ExitCode(IntEnum):
    OK = 0
    REJECTED = 1
    NOT_PARSEABLE = 2
    CLOSED = 3
    AUTH = 4
    UNDETERMINED = 5
    GAPS = 6
    CONFIG = 7


_EXIT_BY_OUTCOME = {
    classify_mod.Outcome.RECORDED: ExitCode.OK,
    classify_mod.Outcome.ALREADY_RESPONDED: ExitCode.OK,
    classify_mod.Outcome.REJECTED: ExitCode.REJECTED,
    classify_mod.Outcome.CLOSED: ExitCode.CLOSED,
    classify_mod.Outcome.AUTH_FAIL: ExitCode.AUTH,
    classify_mod.Outcome.UNKNOWN: ExitCode.UNDETERMINED,
}


def decide_exit(outcome: "classify_mod.Outcome") -> ExitCode:
    return _EXIT_BY_OUTCOME[outcome]


def load_profile(path: Path | None = None) -> str | None:
    """The Chrome profile pinned in config, or None if unset/absent.

    Returning None (not raising) lets main() print the available accounts, which
    is more useful than a bare error when the operator has not chosen yet.
    """
    path = path or PROFILE_CONFIG
    if not path.exists():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    value = data.get("chrome", {}).get("profile")
    return value or None


def _browser_argv(url: str, platform: str) -> list[str] | None:
    """The launcher argv for opening `url` on this OS, or None if none is known.

    Windows is not handled here — `open_in_browser` opens it via
    `os.startfile` instead, since cmd.exe's argv form would parse `&` in the
    URL's query string as a command separator.
    """
    if platform == "darwin":
        return ["open", url]
    if platform.startswith("linux"):
        return ["xdg-open", url]
    return None


def open_in_browser(url: str, platform: str = sys.platform) -> None:
    """Start the browser fallback loading in parallel. Costs nothing if unused,
    and never raises — an unknown OS or a missing launcher just means no tab
    opens (macOS behaviour is unchanged: `open`; Windows uses `os.startfile`,
    not a shell, so `&` in the URL's query string is never parsed as a command
    separator).

    `platform` is bound to `sys.platform` at import time, not per-call — that's
    intentional and benign, since the OS a process runs on is a build constant.
    """
    try:
        if platform == "win32":
            # os.startfile is the correct Windows API for opening a URL: no shell,
            # so a query string containing & is not parsed as a command separator.
            # It exists only on Windows, hence getattr — this module must stay
            # importable on macOS/Linux.
            startfile = getattr(os, "startfile", None)
            if startfile is not None:
                startfile(url)
            return
        argv = _browser_argv(url, platform)
        if argv is None:
            return
        subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fastform.fire")
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-p", "--profile", help="Chrome profile name; overrides config/profile.toml")
    ap.add_argument(
        "--no-browser", action="store_true", help="skip opening the fallback tab"
    )
    ap.add_argument(
        "--force", action="store_true", help="submit even if required answers are missing"
    )
    args = ap.parse_args(argv)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    # Resolve the Chrome profile before anything else. Refusing to guess is
    # deliberate: the wrong profile submits as the wrong person. The CLI flag
    # beats config/profile.toml's [chrome] profile.
    profile = args.profile or load_profile()

    # Acquire the Cookie header via the configured auth method. For live-read
    # this decrypts Chrome's store at call time (never a saved header — Chrome
    # rotates the session token continuously and a captured header dies within
    # minutes); a NoProfile here means no profile was chosen for that path.
    try:
        cookie = cookies.acquire_cookie_header(profile)
    except cookies.NoProfile:
        print("NO PROFILE SET. Set [chrome] profile in config/profile.toml "
              "(or pass --profile), or set [auth] method = \"stored\".")
        try:
            for prof, email in cookies.resolve_accounts():
                print(f"  {prof.name:12} {email or '(not authenticated)'}")
        except cookies.ChromeCookieError as exc:
            print(f"  (could not list profiles: {exc})")
        return int(ExitCode.CONFIG)
    except cookies.StoredCredentialMissing as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    except cookies.LiveUnsupported as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    except cookies.AuthExpired as exc:
        print(f"AUTH: {exc}")
        return int(ExitCode.AUTH)
    except cookies.ChromeCookieError as exc:
        print(f"COOKIE ERROR: {exc}")
        return int(ExitCode.CONFIG)

    if not args.no_browser:
        open_in_browser(args.url)

    parts = urllib.parse.urlsplit(args.url)
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        path = parts.path + ("?" + parts.query if parts.query else "")
        page = conn.get(path, cookie)

        # Auth check BEFORE parsing. A signed-out sign-in-required form still
        # serves the full question structure at HTTP 200, so parsing would
        # succeed and we would only learn the truth from a wasted POST.
        if parse.requires_sign_in(page.body):
            print(f"AUTH FAIL: the form loaded signed out for profile {profile!r}.")
            print("That Chrome profile's Google session is not active. Use the browser tab.")
            return int(ExitCode.AUTH)

        email = parse.signed_in_email(page.body)

        try:
            spec = parse.parse(page.body, args.url)
        except parse.NotParseable as exc:
            print(f"NOT PARSEABLE: {exc}")
            if page.status in (301, 302, 303, 307, 308):
                # A shortened forms.gle link lands here. Redirects are not
                # followed at this phase — say so rather than blaming the form.
                print(f"The URL redirected to: {page.location}")
                print("Pass the full https://docs.google.com/forms/d/e/.../viewform URL.")
            else:
                print("Form is closed, already responded to, or deleted.")
            print("Use the browser tab.")
            return int(ExitCode.NOT_PARSEABLE)

        filled = match.fill(spec, match.load_bank())

        if filled.blockers:
            print(f"BLOCKED: {len(filled.blockers)} question(s) the direct POST cannot fill:")
            for question in filled.blockers:
                print(f"  type={question.type}  {question.text}")
            print("Use the browser tab.")
            return int(ExitCode.GAPS)

        if filled.gaps and not args.force:
            print(f"GAPS: {len(filled.gaps)} required question(s) unmatched:")
            for question in filled.gaps:
                print(f"  entry.{question.entry_id}  {question.text}")
            print("\nAdd them to config/answers.toml, or re-run with --force.")
            return int(ExitCode.GAPS)

        try:
            blob = compile_mod.build(spec, filled, cookie, email=email)
        except compile_mod.MissingToken as exc:
            print(f"CANNOT BUILD REQUEST: {exc}")
            print("Use the browser tab.")
            return int(ExitCode.NOT_PARSEABLE)

        result = conn.send(blob)
        outcome = classify_mod.classify(result.status, result.location, result.body)

        print(f"outcome    {outcome.value}")
        print(f"status     {result.status}")
        print(f"elapsed    {result.elapsed_ms:.1f} ms")
        print(f"confidence {filled.confidence:.2f}")
        print(f"account    {email or '(none detected)'}")

        if outcome is classify_mod.Outcome.UNKNOWN:
            print("\nSubmission status is UNDETERMINED. Check the response sheet.")

        return int(decide_exit(outcome))
    except OSError as exc:
        # A socket-level failure anywhere in connect/get/send. Conservatively
        # UNDETERMINED: if it happened during the send the submission may or may
        # not have landed, and erring toward "check the sheet" never risks a
        # duplicate the way an automatic resend would.
        print(f"NETWORK ERROR: {exc}")
        print("Nothing may have sent — but if this was mid-submit, check the")
        print("response sheet before retrying. Otherwise use the browser tab.")
        return int(ExitCode.UNDETERMINED)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
