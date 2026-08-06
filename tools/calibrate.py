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
from fastform import cookies, match, parse  # noqa: E402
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
