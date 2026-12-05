"""Per-bot efficiency metrics from a spicebot JSONL log.

python tools/analyze.py logs/alpha_*.jsonl
"""
from __future__ import annotations

import glob
import json
import sys


def analyze(path: str) -> dict:
    recs = [json.loads(line) for line in open(path, encoding="utf-8")]
    me = next((r.get("team") for r in recs if r["kind"] == "identified"), "?")
    out = {"file": path, "team": me}
    out["auction_spend"] = sum(int(r.get("price") or 0) for r in recs
                               if r["kind"] == "auction_closed" and r.get("winner") == me)
    orders = [r for r in recs if r["kind"] == "order" and r.get("status") == 200]
    out["orders"] = len(orders)
    out["contract_spend"] = sum(int(r["cost"]) for r in orders)
    out["cancel_queued"] = sum(1 for r in recs if r["kind"] == "cancel_queued")
    out["cancel_overflow"] = sum(1 for r in recs if r["kind"] == "cancel_overflow")
    dec = [r for r in recs if r["kind"] == "decision"]
    waste = stockout = sold_units = 0
    price_sum = price_n = 0
    for r in dec:
        for s, q in (r.get("scheduled") or {}).items():
            waste += max(0, q - (r.get("delivered") or {}).get(s, 0))
        for s, inv in (r.get("inv") or {}).items():
            p = (r.get("prices") or {}).get(s, 0)
            if inv == 0 and p < 999_999:
                stockout += 1
        for s, v in (r.get("sold") or {}).items():
            sold_units += v
        for s, p in (r.get("prices") or {}).items():
            if p < 999_999:
                price_sum += p
                price_n += 1
    out["wasted_units"] = waste
    out["stockout_store_ticks"] = stockout
    out["sold_units"] = sold_units
    out["avg_price"] = round(price_sum / price_n, 2) if price_n else None
    out["avg_unit_cost"] = round(sum(r.get("unit_cost", 0) for r in dec) / len(dec), 2) if dec else None
    if dec:
        out["final_ratings"] = dec[-1].get("ratings")
        out["decision_ms_max"] = max(r["ms"] for r in dec)
    fin = [r for r in recs if r["kind"] == "finished"]
    if fin:
        out["score"] = fin[-1]["lb"].get(me, [None])[0]
    return out


if __name__ == "__main__":
    for pat in sys.argv[1:]:
        for f in glob.glob(pat):
            print(json.dumps(analyze(f)))
