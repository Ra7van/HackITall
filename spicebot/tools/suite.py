"""Robustness suite: the same roster plays several scenarios that differ in map AND game settings
(demand elasticity k, demand per customer, starting cash, contract-length fraction, rating scales).
Nothing in the bot may depend on one map family or on default settings; this suite checks that.

python tools/suite.py --name robust1 --variants CUR_a=configs/cur.json ... --scenarios-file tools/scenarios.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.analyze import analyze  # noqa: E402
from tools.tournament import TEAMS  # noqa: E402

DEFAULT_SCENARIOS = [
    {"name": "random-shelves", "mapId": 4, "extra": {}},
    {"name": "split-shelves,price60,k2.5,dpc1.2", "mapId": 5, "extra": {"demandElasticityK": 2.5, "demandPerCustomer": 1.2}},
    {"name": "zone-shelves,price8,pop600,k4,cash300k", "mapId": 6, "extra": {"demandElasticityK": 4.0, "startingBalance": 300000}},
    {"name": "total-shelves,3/zone,frac0.2,delta0.08", "mapId": 7, "extra": {"maxContractDurationFraction": 0.2, "ratingDeltaScale": 0.08}},
    {"name": "zone-shelves,defaults", "mapId": 2, "extra": {}},
    {"name": "random-shelves,dpc2,target0.7", "mapId": 4, "extra": {"demandPerCustomer": 2.0, "fulfillmentTarget": 0.7}},
]


def group(v: str) -> str:
    return "SORTER" if re.fullmatch(r"S\d+", v) else v.split("_")[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--name", required=True)
    ap.add_argument("--ticks", type=int, default=150)
    ap.add_argument("--tick-ms", type=int, default=2000)
    ap.add_argument("--round-s", type=int, default=2)
    ap.add_argument("--variants", nargs="+", required=True)
    ap.add_argument("--scenarios-file")
    a = ap.parse_args()
    scenarios = json.load(open(a.scenarios_file)) if a.scenarios_file else DEFAULT_SCENARIOS
    variants = [v.split("=", 1) for v in a.variants]
    teams = TEAMS[:len(variants)]
    out_dir = os.path.join(ROOT, "tournament", a.name)
    os.makedirs(out_dir, exist_ok=True)
    res_path = os.path.join(out_dir, "results.jsonl")
    for i, sc in enumerate(scenarios):
        import shutil
        shutil.rmtree(os.path.join(ROOT, "memory"), ignore_errors=True)
        slots = teams[i % len(teams):] + teams[:i % len(teams)]
        players, vmap = [], {}
        for j, (name, cfg) in enumerate(variants):
            players.append(f"spice@{cfg}:{slots[j]}")
            vmap[f"Team {slots[j].capitalize()}"] = name
        log_dir = os.path.join(out_dir, f"s{i}")
        extra = dict(sc.get("extra") or {})
        cmd = [sys.executable, os.path.join(ROOT, "tools", "match.py"), "--server", a.server, "--map-id", str(sc["mapId"]),
               "--ticks", str(a.ticks), "--tick-ms", str(a.tick_ms), "--round-s", str(a.round_s), "--start-delay", "6",
               "--log-dir", log_dir, "--json-out", res_path, "--extra", json.dumps(extra), "--players", *players]
        print(f"[scenario {i}] {sc['name']}", flush=True)
        subprocess.run(cmd, cwd=ROOT, timeout=3600, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        lines = open(res_path, encoding="utf-8").read().splitlines() if os.path.exists(res_path) else []
        idx = next((k for k in range(len(lines) - 1, -1, -1) if json.loads(lines[k]).get("log_dir") == log_dir), None)
        if idx is None:
            print(f"[scenario {i}] no result (aborted?)", flush=True)
            continue
        row = json.loads(lines[idx])
        row["variants"], row["scenario"] = vmap, sc
        row["metrics"] = {}
        for fn in os.listdir(log_dir):
            if fn.endswith(".jsonl"):
                an = analyze(os.path.join(log_dir, fn))
                row["metrics"][an["team"]] = an
        verify = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "verify.py"), log_dir, "--json"],
                                cwd=ROOT, capture_output=True, text=True)
        try:
            row["verify"] = json.loads(verify.stdout)
        except ValueError:
            row["verify"] = []
        lines[idx] = json.dumps(row)
        open(res_path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        summarize(res_path)


def summarize(res_path: str) -> None:
    rows = [json.loads(x) for x in open(res_path, encoding="utf-8") if x.strip()]
    rel: dict[str, list[float]] = {}
    groups: list[str] = []
    for r in rows:
        for v in (r.get("variants") or {}).values():
            if group(v) not in groups:
                groups.append(group(v))
    groups = sorted(groups, key=lambda g: (g == "SORTER", g != "CUR", g))
    print(f"\n{'scenario':42s} " + " ".join(f"{g:>7s}" for g in groups) + "   verify(ours) P/A")
    for r in rows:
        vm = r.get("variants") or {}
        s = {e["teamName"]: e["score"] for e in r["lb"]}
        by: dict[str, list[int]] = {}
        for t, v in vm.items():
            if t in s:
                by.setdefault(group(v), []).append(s[t])
        base = statistics.mean(by.get("CUR", [1]))
        for g, xs in by.items():
            rel.setdefault(g, []).append(statistics.mean(xs) / base)
        prob = aten = 0
        for rep in r.get("verify") or []:
            if group(vm.get(rep["team"], "S0")) == "SORTER":
                continue
            prob += sum(1 for c in rep["checks"] if c["status"] == "PROBLEMA")
            aten += sum(1 for c in rep["checks"] if c["status"] == "ATENTIE")
        cells = " ".join(f"{statistics.mean(by[g]) / base:7.2f}" if g in by else f"{'-':>7s}" for g in groups)
        print(f"{(r.get('scenario') or {}).get('name', '?')[:42]:42s} {cells}   {prob}/{aten}")
    print(f"{'MEAN vs CUR':42s} " + " ".join(
        f"{statistics.mean(rel[g]):7.2f}" if g in rel else f"{'-':>7s}" for g in groups),
        flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--summary":
        summarize(sys.argv[2])
    else:
        main()
