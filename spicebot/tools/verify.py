"""Automatic verification report for spicebot runs.

Reads the bot's JSONL logs (one or more files per team; a restarted bot writes a second file)
and checks that the bot did what it is supposed to do. Every check prints OK / ATENTIE / PROBLEMA
with the numbers behind it.

  python tools/verify.py logs/big40b              # every *.jsonl in the folder
  python tools/verify.py "logs/alpha_*.jsonl"     # selected files
  python tools/verify.py logs/big40b --json       # machine-readable

Exit code 1 if any check is PROBLEMA.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
import sys
from collections import defaultdict

FREEZE = 999_999

# thresholds: (warn, fail)
T_MODEL_EXACT = (0.60, 0.40)        # share of exact next-tick sales forecasts (unbound ticks)
T_MODEL_MAE = (2.0, 5.0)            # mean absolute error, units
T_DECISION_GAP = (1, 3)             # ticks without a decision (excluding a restart)
T_DECISION_MS = (1.0, 1.25)         # max decision time / budget
T_STOCKOUT = (0.05, 0.15)           # share of store-ticks without stock (after the first 5 ticks)
T_WASTE = (0.02, 0.06)              # discarded units / sold units
T_LATE_BIDS = (0.05, 0.15)          # ROUND_EXPIRED / bids
T_RECONNECT_S = (5.0, 20.0)         # seconds from stream loss to reconnection
T_OPENING_MS = (800.0, 2000.0)      # time to send the opening contracts


def load(path: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def grade(value: float, warn: float, fail: float, higher_is_better: bool = False) -> str:
    if higher_is_better:
        return "OK" if value >= warn else ("ATENTIE" if value >= fail else "PROBLEMA")
    return "OK" if value <= warn else ("ATENTIE" if value <= fail else "PROBLEMA")


class Report:
    def __init__(self, team: str, files: list[str]) -> None:
        self.team = team
        self.files = files
        self.checks: list[dict] = []

    def add(self, name: str, status: str, detail: str) -> None:
        self.checks.append({"check": name, "status": status, "detail": detail})


def verify_team(team: str, files: list[str]) -> Report:
    rep = Report(team, files)
    runs = [load(f) for f in sorted(files, key=lambda f: os.path.getmtime(f))]
    recs = [r for run in runs for r in run]

    # 1. identity / map
    worlds = [r for r in recs if r["kind"] == "world"]
    if any(r["kind"] == "identified" for r in recs) and worlds:
        w = worlds[-1]
        rep.add("Identificare si harta", "OK",
                f"{w.get('stores')} outposturi, {w.get('zones')} zone, {w.get('suppliers')} furnizori")
    else:
        rep.add("Identificare si harta", "PROBLEMA", "lipseste identificarea sau citirea hartii")

    # 2. errors
    errs = [r for r in recs if r["kind"] in ("error", "price_error")]
    rep.add("Erori", "OK" if not errs else "PROBLEMA",
            f"{len(errs)} erori" + (f" (prima: {str(errs[0])[:140]})" if errs else ""))

    # 3. auction
    won = [r for r in recs if r["kind"] == "auction_closed" and r.get("winner") == team]
    spent = sum(int(r.get("price") or 0) for r in won)
    n_won = len({r.get("store") for r in won})
    st = "OK" if n_won >= 2 else ("ATENTIE" if n_won == 1 else "PROBLEMA")
    rep.add("Licitatie: outposturi castigate", st,
            f"{n_won} ({', '.join(str(r.get('store')) for r in won)}), platit {spent:,}")
    bids = [r for r in recs if r["kind"] == "bid"]
    if bids:
        late = sum(1 for r in bids if r.get("code") == "ROUND_EXPIRED")
        ok_b = sum(1 for r in bids if r.get("status") == 200)
        low = sum(1 for r in bids if r.get("code") == "BID_TOO_LOW")
        share = late / len(bids)
        st = grade(share, *T_LATE_BIDS)
        if st != "OK" and late < 2:
            st = "ATENTIE"          # one late bid out of a handful is not a pattern
        rep.add("Licitatie: oferte ajunse la timp", st,
                f"{len(bids)} oferte: {ok_b} acceptate, {low} depasite in acelasi moment, {late} dupa termen ({share:.0%})")
    plans = [r for r in recs if r["kind"] == "auction_plan"]
    over = [r for r in plans if r.get("cap", 0) > r.get("free", 10**12) + 1 and not r.get("must")]
    if plans:
        rep.add("Licitatie: plafon in buget", "OK" if not over else "PROBLEMA",
                f"{len(plans)} decizii; {len(over)} cu plafon peste bugetul liber")

    # 4. opening
    openings = [(i, r) for i, run in enumerate(runs) for r in run if r["kind"] == "opening"]
    resumes = [(i, r) for i, run in enumerate(runs) for r in run if r["kind"] == "resume_midgame"]
    if openings:
        o = openings[0][1]
        ms = float(o.get("ms") or 0)
        rep.add("Deschidere la tick 0", grade(ms, *T_OPENING_MS),
                f"{len(o.get('pending') or [])} contracte trimise in {ms:.0f} ms")
    else:
        rep.add("Deschidere la tick 0", "PROBLEMA" if not resumes else "ATENTIE",
                "nu exista deschidere in log" + (" (doar reluare)" if resumes else ""))
    if len(runs) > 1 or resumes:
        dup = [i for i, _ in openings if i > 0]
        st = "OK" if resumes and not dup else "PROBLEMA"
        rep.add("Reluare dupa restart", st,
                f"{len(runs)} procese; reluari {len(resumes)}"
                + (f" la tick {resumes[0][1].get('tick')}, preturi pastrate {resumes[0][1].get('prices')}" if resumes else "")
                + (f"; ATENTIE: deschidere refacuta in procesul {dup}" if dup else ""))

    # 5. stream
    sse = [r for r in recs if r["kind"] in ("sse_connected", "sse_disconnected")]
    drops, worst = 0, 0.0
    for i, r in enumerate(sse):
        if r["kind"] == "sse_disconnected":
            drops += 1
            nxt = next((x for x in sse[i + 1:] if x["kind"] == "sse_connected"), None)
            gap = (nxt["t"] - r["t"]) if nxt else float("inf")
            worst = max(worst, gap)
    if drops:
        rep.add("Conexiune (SSE)", grade(worst, *T_RECONNECT_S),
                f"{drops} deconectari, cea mai lunga recuperare {worst:.1f} s")
    else:
        rep.add("Conexiune (SSE)", "OK", "nicio deconectare")

    # 6. decisions
    dec = sorted([r for r in recs if r["kind"] == "decision"], key=lambda r: r["tick"])
    if not dec:
        rep.add("Decizii in fiecare tick", "PROBLEMA", "nicio decizie in PLAYING")
        return rep
    ticks = [r["tick"] for r in dec]
    restart_ticks = set()
    for _, r in resumes:
        restart_ticks.update(range(int(r.get("tick", 0)) - 30, int(r.get("tick", 0)) + 1))
    gaps = [(a, b) for a, b in zip(ticks, ticks[1:]) if b - a > 1 and b not in restart_ticks]
    worst_gap = max((b - a - 1 for a, b in gaps), default=0)
    rep.add("Decizii in fiecare tick", grade(worst_gap, *T_DECISION_GAP),
            f"{len(dec)} decizii (tick {ticks[0]}-{ticks[-1]}); goluri: {gaps[:5] or 'niciunul'}")
    ms = sorted(r["ms"] for r in dec)
    budget = statistics.median([r.get("budget") or 700 for r in dec])
    ratio = ms[-1] / budget if budget else 0
    rep.add("Timp de decizie", grade(ratio, *T_DECISION_MS),
            f"p50 {ms[len(ms) // 2]:.0f} ms, p95 {ms[int(0.95 * len(ms))]:.0f} ms, max {ms[-1]:.0f} ms (buget ~{budget:.0f} ms)")

    # 7. model fidelity: forecast made at t for t+1 vs actual sales at t+1 (only when stock was not limiting)
    by_t = {r["tick"]: r for r in dec}
    errs_m = []
    for t, r in by_t.items():
        n = by_t.get(t + 1)
        if not n or not n.get("sold"):
            continue
        for s, fc in (r.get("forecasts") or {}).items():
            p = (r.get("prices") or {}).get(s, 0)
            sold = (n.get("sold") or {}).get(s)
            inv = (n.get("inv") or {}).get(s)
            if sold is None or fc <= 0 or p >= FREEZE or not inv:
                continue
            errs_m.append(sold - fc)
    if len(errs_m) >= 10:
        exact = sum(1 for e in errs_m if e == 0) / len(errs_m)
        mae = sum(abs(e) for e in errs_m) / len(errs_m)
        st = max(grade(exact, *T_MODEL_EXACT, higher_is_better=True), grade(mae, *T_MODEL_MAE),
                 key=["OK", "ATENTIE", "PROBLEMA"].index)
        rep.add("Model: prognoza vanzarilor", st,
                f"{exact:.0%} exacte din {len(errs_m)}, eroare medie {mae:.2f} unitati")
    else:
        rep.add("Model: prognoza vanzarilor", "ATENTIE", f"prea putine observatii ({len(errs_m)})")
    last = dec[-1]
    dpc, k = last.get("dpc"), last.get("k")
    plaus = dpc is not None and k is not None and 0.5 <= dpc <= 4 and 1.5 <= k <= 8
    rep.add("Parametri estimati", "OK" if plaus else "ATENTIE", f"demandPerCustomer={dpc}, k={k}")

    # 8. pricing sanity
    prices = [(r["tick"], s, p) for r in dec for s, p in (r.get("prices") or {}).items()]
    zero = [x for x in prices if x[2] <= 0]
    sold_frozen = sum(1 for r in dec for s, v in (r.get("sold") or {}).items()
                      if v and by_t.get(r["tick"] - 1, {}).get("prices", {}).get(s, 0) >= FREEZE)
    rep.add("Preturi", "OK" if not zero and not sold_frozen else "PROBLEMA",
            f"{len(zero)} preturi <= 0; {sold_frozen} vanzari cu pret de inghet")
    # 9. stock
    store_ticks = so = raw_zero = 0
    sold_units = waste = 0
    for r in dec:
        sold_units += sum((r.get("sold") or {}).values())
        for s, q in (r.get("scheduled") or {}).items():
            waste += max(0, q - (r.get("delivered") or {}).get(s, 0))
        if r["tick"] <= 5:
            continue
        prev = by_t.get(r["tick"] - 1) or {}
        for s, inv in (r.get("inv") or {}).items():
            if (prev.get("prices") or {}).get(s, 0) >= FREEZE:
                continue
            store_ticks += 1
            if inv != 0:
                continue
            raw_zero += 1
            # a real stockout = demand at our price left unserved. A shelf-bound store that sells exactly what
            # it planned (price chosen so that demand ~= shelf) ends at 0 on purpose and is not counted.
            fc = (prev.get("forecasts") or {}).get(s)
            sold = (r.get("sold") or {}).get(s, 0)
            if fc is None or sold < 0.97 * fc - 1:
                so += 1
    so_share = so / store_ticks if store_ticks else 0
    rep.add("Stoc: tick-uri fara marfa", grade(so_share, *T_STOCKOUT),
            f"{so} din {store_ticks} ({so_share:.1%}) cu cerere nesatisfacuta; "
            f"{raw_zero} tick-uri cu raftul golit (inclusiv vanzari complete planificate)")
    w_share = waste / sold_units if sold_units else 0
    rep.add("Stoc: marfa aruncata (raft plin)", grade(w_share, *T_WASTE),
            f"{waste:,} unitati aruncate la {sold_units:,} vandute ({w_share:.1%})")
    cq = sum(1 for r in recs if r["kind"] == "cancel_queued")
    co = sum(1 for r in recs if r["kind"] == "cancel_overflow")
    unaff = sum(1 for r in recs if r["kind"] == "order_unaffordable" and r.get("tick", 0) > 3)
    orders = sum(1 for r in recs if r["kind"] == "order" and r.get("status") == 200)
    rep.add("Contracte", "OK" if unaff == 0 else "ATENTIE",
            f"{orders} comenzi; anulate din coada {cq}, pentru raft plin {co}; fara bani (dupa tick 3) {unaff}")

    # 10. end
    fin = [r for r in recs if r["kind"] == "finished"]
    if fin:
        lb = fin[-1].get("lb") or {}
        order = sorted(lb, key=lambda t: -lb[t][0])
        pos = order.index(team) + 1 if team in order else None
        rep.add("Final", "OK", f"scor {lb.get(team, [None])[0]:,} - locul {pos} din {len(order)} (clasamentul serverului)"
                if team in lb else "jocul s-a terminat")
    else:
        rep.add("Final", "ATENTIE", "jocul nu s-a terminat in acest log")
    return rep


def collect(paths: list[str]) -> dict[str, list[str]]:
    files = []
    for p in paths:
        if os.path.isdir(p):
            files += glob.glob(os.path.join(p, "*.jsonl"))
        else:
            files += glob.glob(p)
    teams: dict[str, list[str]] = defaultdict(list)
    for f in files:
        team = None
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("kind") == "identified":
                    team = r.get("team")
                    break
        if team:
            teams[team].append(f)
    return teams


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    teams = collect(a.paths)
    if not teams:
        sys.exit("niciun log spicebot gasit")
    reports = [verify_team(t, fs) for t, fs in sorted(teams.items())]
    if a.json:
        print(json.dumps([{"team": r.team, "files": r.files, "checks": r.checks} for r in reports], indent=1))
    else:
        icon = {"OK": "[ OK ]", "ATENTIE": "[ATEN]", "PROBLEMA": "[PROB]"}
        for r in reports:
            print(f"\n=== {r.team}  ({len(r.files)} fisier(e) de log)")
            for c in r.checks:
                print(f"  {icon[c['status']]} {c['check']:34s} {c['detail']}")
        tot = defaultdict(int)
        for r in reports:
            for c in r.checks:
                tot[c["status"]] += 1
        print(f"\nREZUMAT: {len(reports)} boti, {tot['OK']} OK, {tot['ATENTIE']} ATENTIE, {tot['PROBLEMA']} PROBLEMA")
    if any(c["status"] == "PROBLEMA" for r in reports for c in r.checks):
        sys.exit(1)


if __name__ == "__main__":
    main()
