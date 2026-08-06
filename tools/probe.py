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
        f"latency   p50 {lat['p50']:.0f}ms · p95 {lat['p95']:.0f}ms · max {lat['max']:.0f}ms",
        f"throttle  {len(hard)} hard"
        + (f" (first at request #{hard[0].index + 1})" if hard else "")
        + f" · {len(soft)} latency-spike",
        f"verdict   {verdict(len(hard), len(soft), first_hard_ms, interval, duration)}",
    ]
    return "\n".join(lines)
