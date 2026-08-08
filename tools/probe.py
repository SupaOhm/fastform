"""Rate-limit probe (experiment E8): does Google throttle race's poll interval?

Fires GETs at race's interval on one warm connection and reports status codes,
latency percentiles, and throttle signals. It NEVER POSTs, so it appends zero
rows to any response sheet — unlike calibrate, it needs no --yes and is safe on
any form. Reuses the pipeline; does not modify fastform/.
"""

import argparse
import statistics
import sys
import time as time_mod
import urllib.parse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# Running as `python3 tools/probe.py` puts tools/ on sys.path, not the repo
# root, so make the fastform package importable before importing from it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastform import cookies, resolve  # noqa: E402
from fastform.fire import ExitCode, load_profile  # noqa: E402
from fastform.transport import WarmConnection  # noqa: E402

REDIRECTS = (301, 302, 303, 307, 308)
SORRY_HOSTS = ("google.com", "www.google.com")
BODY_MARKERS = (b"/sorry/", b"unusual traffic")
SPIKE_FACTOR = 3
SPIKE_WARMUP = 5


@dataclass
class Sample:
    index: int
    elapsed_ms: float
    status: int
    location: str | None
    kind: str  # "hard", "soft", or ""


def throttle_kind(status, location, body, elapsed_ms, running_median, sample_count) -> str:
    """Classify one GET. Hard = Google pushing back; soft = latency spike."""
    if status in (429, 403):
        return "hard"
    if status in REDIRECTS and location:
        loc = urllib.parse.urlsplit(location)
        if loc.netloc in SORRY_HOSTS and loc.path.startswith("/sorry"):
            return "hard"
    if any(m in body for m in BODY_MARKERS):
        return "hard"
    if (
        sample_count >= SPIKE_WARMUP
        and running_median > 0
        and elapsed_ms > SPIKE_FACTOR * running_median
    ):
        return "soft"
    return ""


def _pct(sorted_values, pct):
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * (pct / 100)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def percentiles(values) -> dict:
    s = sorted(values)
    return {"p50": _pct(s, 50), "p95": _pct(s, 95), "max": s[-1] if s else 0.0}


def status_histogram(samples) -> dict:
    return dict(Counter(s.status for s in samples))


def redirect_destinations(samples) -> dict:
    """Count where redirect responses pointed, keyed by Location."""
    return dict(
        Counter(
            s.location or "(no Location)"
            for s in samples
            if s.status in REDIRECTS
        )
    )


def verdict(hard, soft, first_hard_ms, interval, duration) -> str:
    if hard:
        secs = (first_hard_ms or 0) / 1000
        return (
            f"THROTTLED at {interval}s after ~{secs:.0f}s "
            f"({hard} hard signal(s)) — raise race --interval"
        )
    if soft:
        return f"SOFT — latency degraded ({soft} spike(s)), no hard throttle"
    return f"SAFE at {interval}s over {duration:.0f}s — race interval holds"


def render_report(url, account, samples, interval, duration) -> str:
    hist = status_histogram(samples)
    lat = percentiles([s.elapsed_ms for s in samples])
    hard = [s for s in samples if s.kind == "hard"]
    soft = [s for s in samples if s.kind == "soft"]
    first_hard_ms = ((hard[0].index + 1) * interval * 1000) if hard else None
    status_line = " · ".join(f"{code} x{n}" for code, n in sorted(hist.items()))
    lines = [
        f"probe: {len(samples)} GETs at {interval}s over {duration:.0f}s to",
        f"  {url}  (account {account!r})",
        "",
        f"status    {status_line}",
    ]
    redirs = redirect_destinations(samples)
    if redirs:
        lines.append(
            "redirect  " + " · ".join(f"{n}x {loc}" for loc, n in redirs.items())
        )
    lines += [
        f"latency   p50 {lat['p50']:.0f}ms · p95 {lat['p95']:.0f}ms · max {lat['max']:.0f}ms",
        f"throttle  {len(hard)} hard"
        + (f" (first at request #{hard[0].index + 1})" if hard else "")
        + f" · {len(soft)} latency-spike",
        f"verdict   {verdict(len(hard), len(soft), first_hard_ms, interval, duration)}",
    ]
    return "\n".join(lines)


def probe_loop(get_fn, now_fn, sleep_fn, *, interval, duration) -> list:
    """Fire get_fn() every `interval`s for `duration`s; classify each response.

    get_fn() returns an object with .status, .location, .body, .elapsed_ms.
    The clock is injected (now_fn/sleep_fn) so tests drive it with no real time.
    The spike baseline is the running median of prior non-flagged latencies.
    """
    samples = []
    clean = []
    start = now_fn()
    index = 0
    while now_fn() - start < duration:
        resp = get_fn()
        median = statistics.median(clean) if clean else 0.0
        kind = throttle_kind(
            resp.status, resp.location, resp.body, resp.elapsed_ms, median, len(clean)
        )
        samples.append(Sample(index, resp.elapsed_ms, resp.status, resp.location, kind))
        if kind == "":
            clean.append(resp.elapsed_ms)
        index += 1
        sleep_fn(interval)
    return samples


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tools/probe.py",
        description="GET-only rate-limit probe (E8). Submits nothing; appends no rows.",
    )
    ap.add_argument("-u", "--url", required=True)
    ap.add_argument("-n", "--interval", type=float, default=0.25,
                    help="seconds between GETs (default 0.25, matches race)")
    ap.add_argument("-d", "--duration", type=float, default=60.0,
                    help="seconds to keep polling (default 60, matches race deadline)")
    ap.add_argument("-p", "--profile", help="Chrome profile; overrides config/profile.toml")
    args = ap.parse_args(argv)

    try:
        args.url = resolve.resolve_and_report(args.url)
    except resolve.ResolveError as exc:
        print(f"BAD URL: {exc}")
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
    path = parts.path + ("?" + parts.query if parts.query else "")
    print(f"probing {args.url}  ({args.duration:.0f}s at {args.interval}s, GET-only)...")
    conn = WarmConnection(parts.netloc)
    try:
        conn.connect()
        samples = probe_loop(
            lambda: conn.get(path, cookie),
            time_mod.monotonic,
            time_mod.sleep,
            interval=args.interval,
            duration=args.duration,
        )
    except OSError as exc:
        print(f"NETWORK ERROR: {exc}")
        return int(ExitCode.CONFIG)
    finally:
        conn.close()

    print()
    print(render_report(args.url, profile, samples, args.interval, args.duration))
    return int(ExitCode.OK)


if __name__ == "__main__":
    sys.exit(main())
