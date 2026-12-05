"""Live read-only view of a game: phase, current auction round, who owns what, leaderboard with our bots
marked by version. Uses REST with one of our keys (never a stream) plus the raw events our bot already
received (for the auction). Safe to run while the bots play.

python tools/watch.py --server http://HOST:8080 --keys-file keys_trial2.json --team "Team C 1" \
    --names logs/trial2/names.json --events "logs/trial2/Team_C_1_*.events.jsonl"
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def last_auction(pattern: str) -> dict | None:
    files = sorted(glob.glob(os.path.join(ROOT, pattern)), key=os.path.getmtime)
    if not files:
        return None
    with open(files[-1], "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 200_000))
        lines = f.read().decode("utf-8", errors="ignore").splitlines()
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("event") == "auction":
            return r["data"]
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--keys-file", required=True)
    ap.add_argument("--team", required=True, help="which of our keys to use for REST reads")
    ap.add_argument("--names", help="our names/versions file")
    ap.add_argument("--events", help="glob of one bot's raw events file (for the live auction round)")
    ap.add_argument("--every", type=float, default=2.0)
    a = ap.parse_args()
    key = json.load(open(os.path.join(ROOT, a.keys_file), encoding="utf-8"))[a.team]
    ours = json.load(open(os.path.join(ROOT, a.names), encoding="utf-8")) if a.names else {}
    h = {"X-Api-Key": key}
    while True:
        try:
            gs = requests.get(a.server + "/game/state", headers=h, timeout=5).json()
            lb = requests.get(a.server + "/leaderboard", headers=h, timeout=5).json()
        except (requests.RequestException, ValueError) as e:
            print(f"server unreachable: {e}")
            time.sleep(a.every)
            continue
        disp = gs.get("teamDisplayNames") or {}
        owners: dict[str, list[str]] = {}
        for s in gs.get("stores") or []:
            if s.get("owner"):
                owners.setdefault(s["owner"], []).append(f"{s['name']} ({s.get('rating', 0):.2f})")
        os.system("cls" if os.name == "nt" else "clear")
        print(f"{gs.get('gameName')}   phase {gs.get('phase')}   tick {gs.get('tick')}   "
              f"stores owned {sum(len(v) for v in owners.values())}/{len(gs.get('stores') or [])}   "
              f"[{time.strftime('%H:%M:%S')}]")
        if gs.get("phase") == "AUCTION" and a.events:
            ev = last_auction(a.events)
            if ev:
                left = (ev.get("endsAtEpochMs", 0) / 1000.0) - time.time()
                leader = ev.get("currentLeader")
                print(f"\n  AUCTION round {ev.get('roundId')}: {ev.get('storeName')} (shelf {ev.get('shelfCapacity')}, "
                      f"zones {', '.join(ev.get('zoneNames') or [])})")
                print(f"  high bid {ev.get('currentHighBid', 0):,} by {disp.get(leader, leader) if leader else '-'}"
                      f"   {ev.get('status')}   ends in {max(0, left):.1f}s")
        print(f"\n  {'#':>2} {'team':24s} {'score':>11} {'cash':>11} {'revenue':>11}  stores")
        for i, e in enumerate(lb, 1):
            t = e["teamName"]
            name = disp.get(t) or t
            tag = f"  <== NOI: {ours[t]['version']}" if t in ours else ""
            print(f"  {i:2d} {name[:24]:24s} {e['score']:>11,} {e['balance']:>11,} {e['totalRevenue']:>11,}  "
                  f"{'; '.join(owners.get(t, []))[:60]}{tag}")
        time.sleep(a.every)


if __name__ == "__main__":
    main()
