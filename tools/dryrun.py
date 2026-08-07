"""Build the request `fire` would POST, print it, and send nothing.

Runs the full pipeline except the send: resolve the Chrome profile, read live
cookies, GET the form, parse, match, compile — then render the request with the
live Cookie header redacted. There is deliberately no `conn.send` in this file;
the only module that sends is `fastform/fire.py`, which this tool does not touch.
"""

import argparse
import sys
import urllib.parse
from pathlib import Path

# Running as `python3 tools/dryrun.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse, resolve  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402


def redact_cookie(header_value: str) -> str:
    """Replace a live Cookie header with a count — never the value.

    The Cookie header is the one live secret in the request; printing it would
    write the Google session into terminal scrollback and any captured logs.
    """
    count = len([c for c in header_value.split(";") if c.strip()])
    return f"<live session — {count} cookies, hidden>"


def render_request(blob: compile_mod.RequestBlob) -> str:
    """The request `fire` would POST, rendered for reading, Cookie redacted."""
    lines = [f"POST {blob.path}"]
    for name, value in blob.headers.items():
        shown = redact_cookie(value) if name == "Cookie" else value
        lines.append(f"  {name}: {shown}")
    lines.append("")
    lines.append(f"body ({len(blob.body.encode('utf-8'))} bytes):")
    lines.append(f"  {blob.body}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/dryrun.py",
        description="Build the request fire would POST and print it, sending nothing.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument(
        "-p", "--profile", help="Chrome profile name; overrides config/profile.toml"
    )
    ap.add_argument(
        "--force", action="store_true", help="preview even if required answers are missing"
    )
    args = ap.parse_args(argv)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    # Resolve the profile first, exactly as fire does — the preview is only
    # meaningful for the account that would actually submit.
    profile = args.profile or load_profile()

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

    parts = urllib.parse.urlsplit(args.url)
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        path = parts.path + ("?" + parts.query if parts.query else "")
        page = conn.get(path, cookie)
    except OSError as exc:
        print(f"NETWORK ERROR: {exc}")
        print("Could not fetch the form to preview it.")
        return int(ExitCode.CONFIG)
    finally:
        conn.close()

    # Auth check before parsing: a sign-in-required form serves HTTP 200 with
    # the whole structure while signed out, so parsing proves nothing about auth.
    if parse.requires_sign_in(page.body):
        print(f"AUTH FAIL: the form loaded signed out for profile {profile!r}.")
        return int(ExitCode.AUTH)

    email = parse.signed_in_email(page.body)

    try:
        spec = parse.parse(page.body, args.url)
    except parse.NotParseable as exc:
        print(f"NOT PARSEABLE: {exc}")
        return int(ExitCode.NOT_PARSEABLE)

    filled = match.fill(spec, match.load_bank())

    if filled.blockers:
        print(f"BLOCKED: {len(filled.blockers)} question(s) the direct POST cannot fill:")
        for question in filled.blockers:
            print(f"  type={question.type}  {question.text}")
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
        return int(ExitCode.NOT_PARSEABLE)

    print(f"form       {spec.form_id}")
    print(f"account    {email or '(none detected)'}")
    print(
        f"questions  {len(spec.questions)} total · {len(filled.pairs)} matched · "
        f"{len(filled.gaps)} gaps · {len(filled.blockers)} blockers · "
        f"confidence {filled.confidence:.2f}"
    )
    print()
    print(render_request(blob))
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
