"""Learned store valuation (offline study, does not touch the bot).

Builds a dataset  store -> scale-free features known before the auction -> realized operating profit
(relative to the other logged stores of the same game), compares the existing value formulas and a
ridge regression, validated leave-one-MAP-out (the model must predict maps it has never seen).
"""
from __future__ import annotations

import glob
import json
import math
import os
import re
import statistics as st
import sys
import zipfile
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# which map file each tournament game used (server map ids differed between server restarts)
# robust1/2/3 ran on one server instance; its archives (with the server's renamed store names) are in maps/server/
SERVER_B = {i: f"server/map{i}" for i in range(2, 8)}
GAMES = []
for res, n in (("robust1", 6), ("robust3", 6), ("robust2", 1)):
    path = os.path.join(ROOT, "tournament", res, "results.jsonl")
    if not os.path.exists(path):
        continue
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        sc = r.get("scenario") or {}
        d = r["log_dir"]
        idx = int(os.path.basename(d)[1:])
        if idx >= n:
            continue
        GAMES.append((res, os.path.relpath(d, ROOT), SERVER_B[sc["mapId"]]))
GAMES.append(("big40", "logs/big40", "map40"))


def parse_map(name: str) -> dict:
    z = zipfile.ZipFile(os.path.join(ROOT, "maps", name + ".zip"))
    zones, cur = [], None
    for line in z.read("zones.yaml").decode().splitlines():
        m = re.match(r'\s*-\s*name:\s*"?(.+?)"?\s*$', line)
        if m:
            cur = {"name": m.group(1), "stores": []}
            zones.append(cur)
            continue
        m = re.match(r"\s*population:\s*(\d+)", line)
        if m:
            cur["pop"] = int(m.group(1))
            continue
        m = re.match(r'\s*-\s*"?([^":]+?)"?\s*$', line)   # a store entry: "- name" without a key
        if m and cur is not None:
            cur["stores"].append(m.group(1))
    shelf, nm = {}, None
    for line in z.read("stores.yaml").decode().splitlines():
        m = re.match(r'\s*-\s*name:\s*"?(.+?)"?\s*$', line)
        if m:
            nm = m.group(1)
            continue
        m = re.match(r"\s*shelfCapacity:\s*(\d+)", line)
        if m:
            shelf[nm] = int(m.group(1))
    return {"zones": zones, "shelf": shelf}


def pct(v: float, pool: list[float]) -> float:
    below = sum(1 for x in pool if x < v)
    eq = sum(1 for x in pool if x == v)
    return (below + 0.5 * eq) / len(pool)


def features(mp: dict) -> dict[str, dict[str, float]]:
    stores = list(mp["shelf"])
    split = {s: 0.0 for s in stores}
    total = {s: 0.0 for s in stores}
    nz = {s: 0 for s in stores}
    comp = {s: [] for s in stores}
    duo = {s: 0 for s in stores}
    for z in mp["zones"]:
        n = len(z["stores"])
        for s in z["stores"]:
            split[s] += z["pop"] / n
            total[s] += z["pop"]
            nz[s] += 1
            comp[s].append(n)
            if n == 2:
                duo[s] = 1
    shelf = mp["shelf"]
    v2 = {s: 0.0 for s in stores}
    for z in mp["zones"]:
        n = len(z["stores"])
        for s in z["stores"]:
            v2[s] += z["pop"] * (1.0 / n) ** 0.5
    v2 = {s: min(v2[s], shelf[s] / 0.54) for s in stores}     # same shape as the bot's v2 (cap = shelf/(dpc*buy share))
    cap_ratio = {s: math.log(max(1.0, shelf[s]) / max(1.0, split[s])) for s in stores}
    med_cap = st.median(cap_ratio.values())
    out = {}
    sv, tv, hv, v2v = list(split.values()), list(total.values()), list(shelf.values()), list(v2.values())
    mean_comp = st.mean(st.mean(c) for c in comp.values())
    for s in stores:
        out[s] = {
            "split_pct": pct(split[s], sv), "total_pct": pct(total[s], tv), "shelf_pct": pct(shelf[s], hv),
            "multi": 1.0 if nz[s] > 1 else 0.0, "comp_rel": st.mean(comp[s]) / mean_comp - 1.0,
            "cap_rel": cap_ratio[s] - med_cap, "duo": float(duo[s]),
            # existing formulas (for comparison only)
            "_v1": split[s], "_v2": v2[s], "_sorter": 0.5 * pct(shelf[s], hv) + 0.5 * pct(total[s], tv),
            "_v2pct": pct(v2[s], v2v),
        }
    return out


def store_outcomes(log_dir: str) -> dict[str, float]:
    """store name -> operating profit (revenue - units * unit cost) from every spicebot log in the game."""
    out = {}
    for f in glob.glob(os.path.join(ROOT, log_dir, "*.jsonl")):
        recs = [json.loads(x) for x in open(f, encoding="utf-8") if x.strip()]
        me = next((r["team"] for r in recs if r["kind"] == "identified"), None)
        if not me:
            continue
        closed = {r["round"]: r for r in recs if r["kind"] == "auction_closed"}
        id2name = {}
        for r in recs:
            if r["kind"] == "auction_plan" and r.get("round") in closed:
                id2name[str(r["store"])] = closed[r["round"]]["store"]
        dec = sorted([r for r in recs if r["kind"] == "decision"], key=lambda r: r["tick"])
        by_t = {r["tick"]: r for r in dec}
        prof = defaultdict(float)
        for r in dec:
            prev = by_t.get(r["tick"] - 1)
            if not prev:
                continue
            u = r.get("unit_cost") or 0
            for sid, q in (r.get("sold") or {}).items():
                p = (prev.get("prices") or {}).get(sid, 0)
                if p < 999_999:
                    prof[sid] += q * (p - u)
        for sid, v in prof.items():
            if sid in id2name:
                out[id2name[sid]] = v
    return out


def ridge(X: list[list[float]], y: list[float], lam: float) -> list[float]:
    n, k = len(X), len(X[0])
    A = [[sum(X[i][a] * X[i][b] for i in range(n)) + (lam if a == b and a > 0 else 0.0) for b in range(k)] for a in range(k)]
    v = [sum(X[i][a] * y[i] for i in range(n)) for a in range(k)]
    for c in range(k):                      # Gaussian elimination
        piv = max(range(c, k), key=lambda r: abs(A[r][c]))
        A[c], A[piv], v[c], v[piv] = A[piv], A[c], v[piv], v[c]
        for r in range(k):
            if r != c and A[c][c] != 0:
                f = A[r][c] / A[c][c]
                A[r] = [A[r][j] - f * A[c][j] for j in range(k)]
                v[r] -= f * v[c]
    return [v[i] / A[i][i] if A[i][i] else 0.0 for i in range(k)]


def spearman(a: list[float], b: list[float]) -> float:
    ra = [pct(x, a) for x in a]
    rb = [pct(x, b) for x in b]
    return st.correlation(ra, rb) if len(a) > 2 else float("nan")


FEATS = ["split_pct", "total_pct", "shelf_pct", "multi", "comp_rel", "cap_rel", "duo"]


def main() -> None:
    rows = []
    for src, log_dir, mapname in GAMES:
        if not os.path.isdir(os.path.join(ROOT, log_dir)):
            continue
        feats = features(parse_map(mapname))
        outc = store_outcomes(log_dir)
        if len(outc) < 5:
            continue
        mean = st.mean(outc.values())
        for name, p in outc.items():
            if name in feats:
                rows.append({"game": f"{src}:{log_dir}", "map": mapname, "y": p / mean if mean else 0, **feats[name]})
    maps = sorted({r["map"] for r in rows})
    print(f"dataset: {len(rows)} store-games, {len({r['game'] for r in rows})} games, maps {maps}")

    # 1) existing formulas: per-game Spearman correlation with the realized relative profit
    def per_game_corr(key):
        cs = []
        for g in {r["game"] for r in rows}:
            gr = [r for r in rows if r["game"] == g]
            if len(gr) >= 6:
                cs.append(spearman([r[key] for r in gr], [r["y"] for r in gr]))
        return st.mean(cs)
    for key in ("_v1", "_v2", "_sorter", "split_pct", "total_pct", "shelf_pct"):
        print(f"  formula {key:10s}: mean per-game rank correlation with real profit = {per_game_corr(key):+.3f}")

    # 2) ridge regression, leave-one-map-out
    for lam in (0.5, 2.0, 8.0):
        preds = {}
        for held in maps:
            train = [r for r in rows if r["map"] != held]
            X = [[1.0] + [r[f] for f in FEATS] for r in train]
            w = ridge(X, [r["y"] for r in train], lam)
            for r in rows:
                if r["map"] == held:
                    preds[id(r)] = sum(wi * xi for wi, xi in zip(w, [1.0] + [r[f] for f in FEATS]))
        for r in rows:
            r["_pred"] = preds[id(r)]
        print(f"  ridge lam={lam:<4} (leave-one-map-out): mean per-game rank corr = {per_game_corr('_pred'):+.3f}")
        by_map = {}
        for m in maps:
            mr = [r for r in rows if r["map"] == m]
            by_map[m] = round(spearman([r["_pred"] for r in mr], [r["y"] for r in mr]), 2)
        print("     per held-out map:", by_map)
    X = [[1.0] + [r[f] for f in FEATS] for r in rows]
    w = ridge(X, [r["y"] for r in rows], 2.0)
    print("  weights (all data, lam=2):", {k: round(v, 3) for k, v in zip(["bias"] + FEATS, w)})
    json.dump({"features": FEATS, "weights": w}, open(os.path.join(ROOT, "experiments", "learned_value_weights.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
