"""Measure the request round trip to a game server, the way the bot's bid connection sees it.

Run it Sunday morning (before the bot, or between rounds) with our key: it only sends GET /teams/me on
one kept-alive connection, spaced out, so it is light and never touches /admin or the stream.

python tools/ping.py --server http://HOST:PORT --api-key OUR_KEY [-n 30] [--gap-ms 200]

Prints RTT percentiles and the send lead the adaptive snipe would start from (srtt + k*rttvar + reserve).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # spicebot/


def _q(xs: list[float], q: float) -> float:
    s = sorted(xs)
    if not s:
        return float("nan")
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def summarize(samples: list[float], failures: int = 0, k: float = 4.0, reserve_ms: float = 40.0) -> dict:
    """Percentiles of the RTT samples (ms) and the lead an RFC 6298 estimator would give after them."""
    xs = [float(x) for x in samples if x is not None and x > 0]
    out = {"n": len(xs), "failures": failures}
    if not xs:
        return out
    srtt, rttvar = xs[0], xs[0] / 2.0
    for x in xs[1:]:
        rttvar = 0.75 * rttvar + 0.25 * abs(srtt - x)
        srtt = 0.875 * srtt + 0.125 * x
    out.update(min=min(xs), p50=_q(xs, 0.5), p90=_q(xs, 0.9), p95=_q(xs, 0.95), max=max(xs),
               mean=sum(xs) / len(xs), srtt=srtt, rttvar=rttvar, lead_ms=srtt + k * rttvar + reserve_ms)
    return {key: (round(v, 1) if isinstance(v, float) else v) for key, v in out.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description="Measure request RTT to the game server.")
    ap.add_argument("--server", required=True)
    ap.add_argument("--api-key", default=os.environ.get("SPICE_API_KEY"))
    ap.add_argument("-n", type=int, default=30)
    ap.add_argument("--gap-ms", type=int, default=200)
    a = ap.parse_args()
    if not a.api_key:
        ap.error("give --api-key (or set SPICE_API_KEY)")
    sys.path.insert(0, ROOT)
    from spicebot.transport import RestClient
    rest = RestClient(a.server, a.api_key)
    samples, fails = [], 0
    for _ in range(max(1, a.n)):
        x = rest.warm_bid_connection()
        if x is None:
            fails += 1
        else:
            samples.append(x)
        time.sleep(a.gap_ms / 1000.0)
    s = summarize(samples, fails)
    print(" ".join(f"{k}={v}" for k, v in s.items()))


if __name__ == "__main__":
    main()
