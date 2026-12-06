"""Old vs new outpost valuation against the real revenue of each outpost in a server dump.

python tools/value_check.py <dump_dir> [<dump_dir> ...]

A dump dir has results.json, stores_by_tick.csv and db/{zones,stores,zone_stores,suppliers}.csv.
Both formulas are evaluated as at the start of the auction (no owners); the correlation is taken over the
outposts that had an owner (only those have a revenue).
"""
from __future__ import annotations

import csv
import json
import os
import sys
from collections import defaultdict
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spicebot.auction import AuctionEngine  # noqa: E402
from spicebot.config import BotConfig  # noqa: E402
from spicebot.state import StoreInfo, World, ZoneInfo  # noqa: E402


def _rows(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_dump(d: str) -> tuple[World, dict, dict[int, int], list[str]]:
    """World as at auction start, the game record, revenue per store id, team names."""
    with open(os.path.join(d, "results.json"), encoding="utf-8") as f:
        g = json.load(f)["game"]
    map_id = str(g["mapId"])
    w = World()
    w.team_name = "__value_check__"
    w.auction_settings = {"startingBalance": int(g["startingBalance"]),
                          "maxStoresPerTeam": int(g.get("auctionMaxStoresPerTeam") or 2)}
    zones = {int(r["ID"]): r for r in _rows(os.path.join(d, "db", "zones.csv")) if r["MAP_ID"] == map_id}
    stores = {int(r["ID"]): r for r in _rows(os.path.join(d, "db", "stores.csv"))}
    for zid, r in zones.items():
        w.zones[zid] = ZoneInfo(id=zid, name=r["NAME"], pop=int(r["POPULATION"]))
    for r in _rows(os.path.join(d, "db", "zone_stores.csv")):
        zid, sid = int(r["ZONE_ID"]), int(r["STORE_ID"])
        if zid not in w.zones or sid not in stores:
            continue
        if sid not in w.stores:
            w.stores[sid] = StoreInfo(id=sid, name=stores[sid]["NAME"], shelf=int(stores[sid]["SHELF_CAPACITY"] or 0))
            w.store_by_name[w.stores[sid].name] = sid
        w.stores[sid].zones.append(zid)
        w.zones[zid].store_ids.append(sid)
    prices = [int(r["PRICE_PER_UNIT"]) for r in _rows(os.path.join(d, "db", "suppliers.csv")) if r["MAP_ID"] == map_id]
    w.suppliers = {i: SimpleNamespace(price=p) for i, p in enumerate(prices)}
    rev: dict[int, int] = defaultdict(int)
    teams: set[str] = set()
    for r in _rows(os.path.join(d, "stores_by_tick.csv")):
        if r["owner"]:
            rev[int(r["store_id"])] += int(r["revenue"] or 0)
            teams.add(r["owner"])
    return w, g, dict(rev), sorted(teams)


def engine(w: World, g: dict, teams: list[str], **cfg) -> AuctionEngine:
    e = AuctionEngine.__new__(AuctionEngine)
    e.cfg = BotConfig(**cfg)
    e.w = w
    avg = sum(s.price for s in w.suppliers.values()) / max(1, len(w.suppliers))
    e.est = SimpleNamespace(reservation=float(g.get("demandElasticityK") or 3.0) * avg,
                            dpc=float(g.get("demandPerCustomer") or 1.5))
    b0 = int(g["startingBalance"])
    e.balances = {t: b0 for t in teams}
    e.participants = list(teams)
    return e


def pearson(x: list[float], y: list[float]) -> float:
    n = len(x)
    if n < 3:
        return float("nan")
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sx = sum((a - mx) ** 2 for a in x) ** 0.5
    sy = sum((b - my) ** 2 for b in y) ** 0.5
    return sxy / (sx * sy) if sx > 0 and sy > 0 else float("nan")


def ranks(x: list[float]) -> list[float]:
    order = sorted(range(len(x)), key=lambda i: x[i])
    r = [0.0] * len(x)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and x[order[j + 1]] == x[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def check(d: str) -> dict:
    w, g, rev, teams = load_dump(d)
    old = engine(w, g, teams).marginal_values(None)
    new = engine(w, g, teams, value_ppo=True).marginal_values(None)
    ids = [s for s in w.stores if s in rev]
    y = [float(rev[s]) for s in ids]
    out = {"game": g.get("gameName"), "stores": len(w.stores), "owned": len(ids)}
    for name, mv in (("old", old), ("new", new)):
        x = [mv.get(s, 0.0) for s in ids]
        out[name] = (pearson(x, y), pearson(ranks(x), ranks(y)))
    return out


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    ok = True
    print(f"{'game':28} {'stores':>6} {'owned':>5}   {'old r':>6} {'old rho':>7}   {'new r':>6} {'new rho':>7}")
    for d in argv:
        r = check(d)
        print(f"{str(r['game'])[:28]:28} {r['stores']:>6} {r['owned']:>5}   {r['old'][0]:>6.2f} {r['old'][1]:>7.2f}"
              f"   {r['new'][0]:>6.2f} {r['new'][1]:>7.2f}")
        ok = ok and r["new"][0] >= r["old"][0]
    print("new >= old on every dump" if ok else "NEW FORMULA IS WORSE on at least one dump")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
