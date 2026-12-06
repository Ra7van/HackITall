"""Live leaderboard for a running campaign, with each team labelled by the bot playing it (read-only, spectator key).

python3 tools/live.py --name ab1 --variants A B BUDGET OLD --fillers rival-escalator rival-sniper ...

Pass the same --name, variant names (in the same order) and --fillers as the campaign command. The current match
is the number of finished matches in tournament/<name>/results.jsonl; teams rotate exactly as in campaign.py.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.campaign import fillers  # noqa: E402
from tools.tournament import TEAMS  # noqa: E402


def labels(match: int, variants: list[str], pool: list[str] | None) -> dict[str, str]:
    teams = TEAMS[:20]
    slots = teams[(3 * match) % 20:] + teams[:(3 * match) % 20]
    out = {f"Team {slots[i].capitalize()}": v for i, v in enumerate(variants)}
    for j, f in enumerate(fillers(20 - len(variants), pool)):
        out[f"Team {slots[len(variants) + j].capitalize()}"] = f.replace("rival-", "")
    return out


def _get(server: str, key: str, path: str):
    req = urllib.request.Request(server + path, headers={"X-Api-Key": key})
    return json.load(urllib.request.urlopen(req, timeout=3))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--key", default="spectator00000000000000000000000")
    ap.add_argument("--name", required=True)
    ap.add_argument("--variants", nargs="+", required=True, help="our variant names, same order as the campaign")
    ap.add_argument("--fillers", nargs="+", default=None)
    ap.add_argument("--ticks", type=int, default=300, help="ticks per match (campaign --ticks)")
    ap.add_argument("--matches", type=int, default=0, help="matches in the campaign (only for the header)")
    ap.add_argument("--every", type=float, default=3.0)
    a = ap.parse_args()
    res = os.path.join(ROOT, "tournament", a.name, "results.jsonl")
    ours = set(a.variants)
    while True:
        done = sum(1 for _ in open(res, encoding="utf-8")) if os.path.exists(res) else 0
        lab = labels(done, a.variants, a.fillers)
        err = ""
        try:
            lb = _get(a.server, a.key, "/leaderboard")
            gs = _get(a.server, a.key, "/game/state")
        except Exception as e:  # noqa: BLE001
            lb, gs, err = [], {}, str(e)
        nz: dict[int, int] = {}
        for z in gs.get("zones") or []:
            for sid in z.get("storeIds") or []:
                nz[sid] = nz.get(sid, 0) + 1
        per: dict[str, list[dict]] = {}
        for st in gs.get("stores") or []:
            if st.get("owner"):
                per.setdefault(st["owner"], []).append(st)
        tick = int(gs.get("tick") or 0)
        frac = min(1.0, tick / a.ticks) if a.ticks else 0.0
        bar = "#" * int(30 * frac) + "." * (30 - int(30 * frac))
        rows = sorted(lb, key=lambda e: -e["score"])
        mine = [e["score"] for e in rows if lab.get(e["teamName"]) in ours]
        riv = [e["score"] for e in rows if lab.get(e["teamName"]) not in ours]
        print("\033[2J\033[H", end="")
        tot = f"/{a.matches}" if a.matches else ""
        print(f"{time.strftime('%H:%M:%S')}  campaign {a.name}  match {done + 1}{tot}  map {gs.get('mapId')}  "
              f"phase {gs.get('phase')}  {err}")
        print(f"tick {tick}/{a.ticks} [{bar}] {100 * frac:.0f}%   owned outposts "
              f"{sum(len(v) for v in per.values())}/{len(gs.get('stores') or [])}")
        if mine and riv:
            print(f"ours avg {sum(mine) / len(mine):,.0f}   best rival {max(riv):,.0f}   rivals avg "
                  f"{sum(riv) / len(riv):,.0f}")
        print(f"   #  {'bot':10} {'team':14} {'score':>10} {'cash':>9} {'revenue':>10}  outposts   price rating")
        for i, e in enumerate(rows, 1):
            who = lab.get(e["teamName"], "?")
            mark = ">>" if who in ours else "  "
            sts = per.get(e["teamName"], [])
            outs = " ".join(("2Z" if nz.get(st["id"], 0) >= 2 else "1Z") for st in sts) or "-"
            prices = [p["price"] for st in sts for p in (st.get("pricing") or []) if p.get("price")]
            price = f"{sum(prices) / len(prices):5.1f}" if prices else "    -"
            rating = f"{sum(st.get('rating') or 0 for st in sts) / len(sts):4.2f}" if sts else "   -"
            print(f"{mark}{i:2}. {who:10} {e['teamName']:14} {e['score']:>10,} {e['balance']:>9,}"
                  f" {e['totalRevenue']:>10,}  {outs:8}  {price}  {rating}")
        sys.stdout.flush()
        time.sleep(a.every)


if __name__ == "__main__":
    main()
