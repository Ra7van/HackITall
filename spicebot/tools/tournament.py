"""Repeated local matches with variants rotated across team slots.

python tools/tournament.py --matches 8 --ticks 150 --variants V0=configs/v0.json V1=configs/aggr.json ...
                           --fillers coop aggressive

Each match: every variant plays once (one team each); fillers take the remaining teams.
Results -> tournament/<name>/results.jsonl + a summary table (score relative to the mean of our bots).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.analyze import analyze  # noqa: E402

TEAMS = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa", "lambda", "mu",
         "nu", "xi", "omicron", "pi", "rho", "sigma", "tau", "upsilon"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--matches", type=int, default=6)
    ap.add_argument("--ticks", type=int, default=150)
    ap.add_argument("--tick-ms", type=int, default=500)
    ap.add_argument("--round-s", type=int, default=2)
    ap.add_argument("--variants", nargs="+", required=True, help="NAME=config.json")
    ap.add_argument("--fillers", nargs="*", default=["coop", "aggressive"])
    ap.add_argument("--name", default=time.strftime("t%Y%m%d-%H%M%S"))
    ap.add_argument("--extra", default="{}")
    ap.add_argument("--teams", type=int, default=8, help="how many team slots to rotate over")
    ap.add_argument("--clear-memory", action="store_true", help="delete spicebot/memory before each match")
    a = ap.parse_args()
    teams = TEAMS[:a.teams]
    variants = [v.split("=", 1) for v in a.variants]
    out_dir = os.path.join(ROOT, "tournament", a.name)
    os.makedirs(out_dir, exist_ok=True)
    res_path = os.path.join(out_dir, "results.jsonl")
    for m in range(a.matches):
        players = []
        slots = teams[m % len(teams):] + teams[:m % len(teams)]
        vmap = {}
        for i, (name, cfg) in enumerate(variants):
            team = slots[i]
            players.append(f"spice@{cfg}:{team}" if cfg != "-" else f"spice:{team}")
            vmap[f"Team {team.capitalize()}"] = name
        for j, f in enumerate(a.fillers):
            players.append(f"{f}:{slots[len(variants) + j]}")
        if a.clear_memory:
            import shutil
            shutil.rmtree(os.path.join(ROOT, "memory"), ignore_errors=True)
        log_dir = os.path.join(out_dir, f"m{m}")
        cmd = [sys.executable, os.path.join(ROOT, "tools", "match.py"), "--server", a.server, "--ticks", str(a.ticks),
               "--tick-ms", str(a.tick_ms), "--round-s", str(a.round_s), "--log-dir", log_dir,
               "--json-out", res_path, "--extra", a.extra, "--players", *players]
        print(f"[match {m}] {' '.join(players)}", flush=True)
        subprocess.run(cmd, cwd=ROOT, timeout=3600, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        # attach variant map + efficiency metrics
        with open(res_path, encoding="utf-8") if os.path.exists(res_path) else open(os.devnull) as f:
            lines = f.read().splitlines()
        idx = next((i for i in range(len(lines) - 1, -1, -1)
                    if json.loads(lines[i]).get("log_dir") == log_dir), None)
        if idx is None:
            print(f"[match {m}] no result written (aborted?) - skipped", flush=True)
            continue
        last = json.loads(lines[idx])
        last["variants"] = vmap
        metrics = {}
        for fn in os.listdir(log_dir):
            if fn.endswith(".jsonl"):
                an = analyze(os.path.join(log_dir, fn))
                metrics[an["team"]] = an
        last["metrics"] = metrics
        lines[idx] = json.dumps(last)
        with open(res_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        summarize(res_path)


def summarize(res_path: str) -> None:
    rows = [json.loads(line) for line in open(res_path, encoding="utf-8") if line.strip()]
    rel: dict[str, list[float]] = {}
    raw: dict[str, list[int]] = {}
    ranks: dict[str, list[int]] = {}
    eff: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        vm = r.get("variants") or {}
        scores = {e["teamName"]: e["score"] for e in r["lb"]}
        ours = [scores[t] for t in vm if t in scores]
        if not ours:
            continue
        mean = statistics.mean(ours)
        order = sorted(scores, key=lambda t: -scores[t])
        for team, v in vm.items():
            if team not in scores:
                continue
            rel.setdefault(v, []).append(scores[team] / mean if mean else 0)
            raw.setdefault(v, []).append(scores[team])
            ranks.setdefault(v, []).append(order.index(team) + 1)
            mt = (r.get("metrics") or {}).get(team) or {}
            for k in ("auction_spend", "wasted_units", "stockout_store_ticks", "cancel_queued", "cancel_overflow",
                      "avg_price", "avg_unit_cost"):
                if mt.get(k) is not None:
                    eff.setdefault(v, {}).setdefault(k, []).append(float(mt[k]))
    print(f"\n{'variant':10s} {'n':>3s} {'rel':>6s} {'rank':>5s} {'score':>10s}  auction  waste stockout cq  co  price  ucost")
    for v in sorted(rel, key=lambda v: -statistics.mean(rel[v])):
        e = eff.get(v, {})
        f = lambda k: statistics.mean(e[k]) if e.get(k) else float("nan")  # noqa: E731
        print(f"{v:10s} {len(rel[v]):3d} {statistics.mean(rel[v]):6.3f} {statistics.mean(ranks[v]):5.2f} "
              f"{statistics.mean(raw[v]):10.0f}  {f('auction_spend'):7.0f} {f('wasted_units'):6.0f} "
              f"{f('stockout_store_ticks'):8.1f} {f('cancel_queued'):3.1f} {f('cancel_overflow'):3.1f} "
              f"{f('avg_price'):6.1f} {f('avg_unit_cost'):6.2f}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--summary":
        summarize(sys.argv[2])
    else:
        main()
