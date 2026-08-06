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
from fastform import cookies, match, parse  # noqa: E402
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
