"""Confirm the stored credential in config/cookies.txt authenticates."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from fastform import cookies                       # noqa: E402
from fastform.fire import ExitCode                 # noqa: E402

def main(argv=None) -> int:
    try:
        signed_in, email = cookies.verify_stored()
    except cookies.StoredCredentialMissing as exc:
        print(f"{exc}")
        return int(ExitCode.CONFIG)
    if signed_in:
        print(f"OK — signed in as {email or '(email not found)'}")
        return int(ExitCode.OK)
    print("NOT SIGNED IN — the stored header does not authenticate; re-capture from DevTools.")
    return int(ExitCode.AUTH)

if __name__ == "__main__":
    sys.exit(main())
