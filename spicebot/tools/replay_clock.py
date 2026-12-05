"""Replay the deadline clock on a recorded game: when would each snipe have fired, v2 vs v3?

Needs the raw stream copy the bot writes with --record-raw (<label>_<stamp>.events.jsonl). For each round
it feeds the same (receive time, round start) sample the bot used to ClockSync, computes the local moment the
snipe would wake for `endsAt - lead`, and compares it with the moment the CLOSED event arrived. A wake-up after
CLOSED is a missed bid (the bot returns without bidding); a very negative value is a bid that leaves early.

python tools/replay_clock.py logs/Ra7van_2_20261205-215255.events.jsonl [--lead-ms 60] [--round-ms 10000]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spicebot.timing import ClockSync  # noqa: E402


def load_rounds(path: str) -> tuple[dict, dict]:
    opens, closes = {}, {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("event") != "auction":
                continue
            d = r.get("data") or {}
            rid, t = d.get("roundId"), float(r.get("t", 0)) * 1000.0
            if d.get("status") == "OPEN" and rid not in opens and not d.get("currentLeader") \
                    and not int(d.get("currentHighBid") or 0):
                opens[rid] = (t, float(d["endsAtEpochMs"]))
            elif d.get("status") == "CLOSED" and rid not in closes:
                closes[rid] = t
    return opens, closes


def replay(opens: dict, closes: dict, drift_aware: bool, lead_ms: float, round_ms: float) -> list[dict]:
    c = ClockSync(drift_aware=drift_aware)
    out = []
    for rid in sorted(opens):
        recv, ends = opens[rid]
        c.add(recv, ends - round_ms)
        target = ends - lead_ms
        fire = target + c.offset(recv)
        for _ in range(6):
            fire = target + c.offset(fire) - (c.uncertainty(fire) if drift_aware else 0.0)
        cl = closes.get(rid)
        out.append({"round": rid, "d_open": recv - (ends - round_ms), "slope": c.slope,
                    "fire_vs_close": (fire - cl) if cl is not None else None})
    return out


def summarize(rows: list[dict]) -> dict:
    xs = [r["fire_vs_close"] for r in rows if r["fire_vs_close"] is not None]
    missed = sum(1 for x in xs if x > 0)
    return {"rounds": len(xs), "missed": missed, "early_over_1s": sum(1 for x in xs if x < -1000),
            "slope_end": round(rows[-1]["slope"], 4) if rows else None}


def main() -> None:
    ap = argparse.ArgumentParser(description="Replay the deadline clock on a recorded game.")
    ap.add_argument("events")
    ap.add_argument("--lead-ms", type=float, default=60.0)
    ap.add_argument("--round-ms", type=float, default=10000.0)
    a = ap.parse_args()
    opens, closes = load_rounds(a.events)
    if not opens:
        print("no auction rounds in", a.events)
        return
    v2 = replay(opens, closes, False, a.lead_ms, a.round_ms)
    v3 = replay(opens, closes, True, a.lead_ms, a.round_ms)
    print(f"{'round':>6} {'d_open':>8} {'v2 wake-close':>14} {'v3 wake-close':>14} {'v3 slope':>9}")
    for x, y in zip(v2, v3):
        f2 = x["fire_vs_close"]
        f3 = y["fire_vs_close"]
        print(f"{x['round']:>6} {x['d_open']:>8.0f} {f2 if f2 is None else round(f2):>14} "
              f"{f3 if f3 is None else round(f3):>14} {y['slope']:>+9.4f}")
    print("v2:", summarize(v2))
    print("v3:", summarize(v3))
    print("wake-close > 0 means the snipe woke after the round had closed (no bid).")


if __name__ == "__main__":
    main()
