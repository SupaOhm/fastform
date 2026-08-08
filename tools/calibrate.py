"""Measure real fire latency: warm connection vs cold socket (experiment E7).

Submits N POSTs each way to a throwaway form and reports p50/p95/max plus what
warming buys. Because every POST appends a row (Google Forms has no dedupe), the
tool refuses to run without --yes. Reuses the pipeline; does not modify fastform/.
"""

import argparse
import sys
import urllib.parse
from pathlib import Path

# Running as `python3 tools/calibrate.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import compile as compile_mod  # noqa: E402
from fastform import cookies, match, parse, resolve  # noqa: E402
from fastform.classify import Outcome, classify  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402


def _pct(sorted_values, pct):
    """Linear-interpolation percentile of an already-sorted list."""
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * (pct / 100)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def percentiles(values) -> dict:
    """p50/p95/max of a list of latencies (ms). Zeroed on empty input."""
    s = sorted(values)
    return {"p50": _pct(s, 50), "p95": _pct(s, 95), "max": s[-1] if s else 0.0}


def summarize(samples) -> dict:
    """Fold a list of (elapsed_ms, Outcome)|None samples into report stats."""
    ok = [s for s in samples if s is not None]
    latencies = [ms for ms, _ in ok]
    recorded = sum(
        1 for _, o in ok if o in (Outcome.RECORDED, Outcome.ALREADY_RESPONDED)
    )
    return {"n": len(ok), "recorded": recorded, **percentiles(latencies)}


def render_report(warm: dict, cold: dict) -> str:
    """The warm-vs-cold comparison, with warm-up savings and a suggested timeout."""
    lines = [
        f"warm (n={warm['n']}):  p50 {warm['p50']:.0f}ms · p95 {warm['p95']:.0f}ms · "
        f"max {warm['max']:.0f}ms · recorded {warm['recorded']}/{warm['n']}",
        f"cold (n={cold['n']}):  p50 {cold['p50']:.0f}ms · p95 {cold['p95']:.0f}ms · "
        f"max {cold['max']:.0f}ms · recorded {cold['recorded']}/{cold['n']}",
    ]
    savings = cold["p50"] - warm["p50"]
    timeout_s = cold["p95"] * 1.5 / 1000
    lines.append(
        f"warm-up saves ~{savings:.0f}ms at p50 · "
        f"suggested timeout ~{timeout_s:.1f}s (cold p95 ×1.5)"
    )
    return "\n".join(lines)


def _one_sample(conn, cookie: str, url: str):
    """One GET->build->POST, returning (elapsed_ms, Outcome), or None on failure."""
    parts = urllib.parse.urlsplit(url)
    path = parts.path + ("?" + parts.query if parts.query else "")
    try:
        page = conn.get(path, cookie)
        spec = parse.parse(page.body, url)
        filled = match.fill(spec, match.load_bank())
        email = parse.signed_in_email(page.body)
        blob = compile_mod.build(spec, filled, cookie, email=email)
        result = conn.send(blob)
    except (OSError, parse.NotParseable, compile_mod.MissingToken):
        return None
    return (result.elapsed_ms, classify(result.status, result.location, result.body))


def run_cold(netloc: str, cookie: str, url: str, n: int) -> list:
    """N samples, each on a brand-new connection (cold-socket latency)."""
    samples = []
    for _ in range(n):
        conn = WarmConnection(netloc)
        try:
            conn.connect()
            samples.append(_one_sample(conn, cookie, url))
        except OSError:
            samples.append(None)
        finally:
            conn.close()
    return samples


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/calibrate.py",
        description="Measure warm-vs-cold fire latency. Submits 2xN real rows.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-n", "--samples", type=int, default=50)
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    ap.add_argument("--yes", action="store_true", help="required: confirm this submits 2xN real rows")
    args = ap.parse_args(argv)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
        return int(ExitCode.CONFIG)

    if not args.yes:
        print(f"This will submit {args.samples * 2} real rows "
              f"({args.samples} warm + {args.samples} cold) to:")
        print(f"  {args.url}")
        print("Point it only at a throwaway form. Re-run with --yes to proceed.")
        return int(ExitCode.CONFIG)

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

    print(f"warm: {args.samples} samples on one connection...")
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        warm = summarize([_one_sample(conn, cookie, args.url) for _ in range(args.samples)])
    finally:
        conn.close()

    print(f"cold: {args.samples} samples on fresh connections...")
    cold = summarize(run_cold(parts.netloc, cookie, args.url, args.samples))

    print()
    print(render_report(warm, cold))
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
