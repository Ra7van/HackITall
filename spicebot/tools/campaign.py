"""Long simulation campaign on a LOCAL server: many 20-team matches, our variants vs the rival bots, with
per-run diagnostics (what went wrong for each of our bots) and a stats report.

python tools/campaign.py --name c1 --matches 30 --maps 2 3 4 --skew-every 2
python tools/campaign.py --report tournament/c1/results.jsonl         # rebuild the report only

Each match: our variants take one team each (slots rotate), the rest is the game-12 rival mix plus archetypes.
Every --skew-every'th match runs with SPICE_CLOCK_SKEW (server clock ~5% fast, 1.5 s step every 30 s, as in
game 15), so the clock fix is tested under the conditions that broke it.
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
from tools.tournament import TEAMS  # noqa: E402

VARIANTS = {
    "BASE": "configs/cur.json",
    "CLOCK": "configs/fix_clock.json",
    "AMT": "configs/fix_amount.json",
    "BUDGET": "configs/fix_budget.json",
    "RATING": "configs/fix_rating.json",
    "ALL": "configs/fix_all.json",
}
FILLERS = ["rival-escalator", "rival-escalator", "rival-escalator", "rival-climber", "rival-climber",
           "rival-climber", "rival-sniper", "rival-sniper", "rival-fixed", "rival-valuer",
           "rival-valuer", "rival-fixed", "coop", "aggressive"]
SKEW = "-0.05,30000,1500"


def parse_variants(specs: list[str] | None) -> dict[str, str]:
    """--variants NAME=config.json ...; the six default variants when not given."""
    if not specs:
        return dict(VARIANTS)
    out = {}
    for sp in specs:
        name, sep, path = sp.partition("=")
        if not sep or not name or not path:
            raise SystemExit(f"bad --variants entry {sp!r}: expected NAME=config.json")
        if name in out:
            raise SystemExit(f"duplicate --variants name {name!r}")
        out[name] = path
    return out


def fillers(n: int, pool: list[str] | None = None) -> list[str]:
    """n rival bots, cycling through `pool` (default FILLERS): fills 20 teams whatever the number of variants."""
    pool = pool or FILLERS
    return [pool[j % len(pool)] for j in range(n)]


def diagnose(path: str) -> dict:
    """Facts from one of our bot's decision logs: what went wrong in this run."""
    recs = []
    for line in open(path, encoding="utf-8"):
        try:
            recs.append(json.loads(line))
        except ValueError:
            pass
    me = next((r.get("team") for r in recs if r.get("kind") == "identified"), None)
    k = lambda kind: [r for r in recs if r.get("kind") == kind]  # noqa: E731
    closes = k("auction_closed")
    plans = {r["round"]: r for r in k("auction_plan")}
    bids = k("bid")
    won = [c for c in closes if c.get("winner") == me]
    lost_planned = []
    for c in closes:
        p = plans.get(c["round"])
        if p and c.get("winner") != me and c.get("price") is not None:
            lost_planned.append({"round": c["round"], "store": c.get("store"), "cap": p.get("cap"),
                                 "price": c.get("price"), "winner": c.get("winner"),
                                 "reachable": (p.get("cap") or 0) > (c.get("price") or 0)})
    errors = [r for r in recs if r.get("kind") in ("error", "exception") or r.get("level") == "error"]
    # overpay of each win: price minus the high bid we saw when the winning bid left (first-price auction);
    # only logs written after high_seen was added to the bid record have it
    overpay = []
    for c in won:
        hit = [b for b in bids if b.get("round") == c["round"] and b.get("status") == 200
               and b.get("amount") == c.get("price") and "high_seen" in b]
        if hit:
            overpay.append({"store": c.get("store"), "price": c.get("price"), "high_seen": hit[-1]["high_seen"],
                            "overpay": c.get("price", 0) - hit[-1]["high_seen"]})
    d = {
        "team": me,
        "stores_won": len(won),
        "won": [(c.get("store"), c.get("price")) for c in won],
        "rounds_planned": len(plans),
        "bids_sent": len(bids),
        "snipe_missed": len(k("snipe_missed")),
        "bid_skip_over_cap": len(k("bid_skip_over_cap")),
        "lost_reachable": sum(1 for x in lost_planned if x["reachable"]),
        "lost_planned": lost_planned,
        "rating_contest_ticks": len(k("rating_contest")),
        "errors": len(errors),
        "overpay": overpay,
    }
    if overpay:
        d["overpay_per_win"] = sum(x["overpay"] for x in overpay) / len(overpay)
    return d


def problems(d: dict, m: dict, rank: int, n_teams: int) -> list[str]:
    out = []
    if d["stores_won"] == 0:
        out.append("no store won")
    elif d["stores_won"] == 1:
        out.append("only 1 store")
    if d["snipe_missed"]:
        out.append(f"{d['snipe_missed']} missed snipes")
    if d["lost_reachable"]:
        out.append(f"lost {d['lost_reachable']} rounds below our cap (bid too low or too late)")
    if d["errors"]:
        out.append(f"{d['errors']} errors")
    for x in d.get("overpay") or []:
        if x["price"] and x["overpay"] > 0.5 * x["price"]:
            out.append(f"overpaid {x['store']}: {x['price']} with {x['high_seen']} visible")
    so = m.get("stockout_store_ticks") or 0
    if so > 15:
        out.append(f"stockouts {so:.0f} store-ticks")
    if (m.get("wasted_units") or 0) > 500:
        out.append(f"waste {m['wasted_units']:.0f} units")
    if rank > n_teams // 2:
        out.append(f"bottom half (rank {rank})")
    return out


def run(a) -> None:
    out_dir = os.path.join(ROOT, "tournament", a.name)
    os.makedirs(out_dir, exist_ok=True)
    res_path = os.path.join(out_dir, "results.jsonl")
    done = sum(1 for _ in open(res_path, encoding="utf-8")) if os.path.exists(res_path) else 0
    teams = TEAMS[:20]
    variants = parse_variants(a.variants)
    names = list(variants)
    if not 1 <= len(names) <= 20:
        raise SystemExit("between 1 and 20 variants")
    for m in range(done, done + a.matches):
        map_id = a.maps[m % len(a.maps)]
        skew = a.skew_every > 0 and m % a.skew_every == a.skew_every - 1
        slots = teams[(3 * m) % 20:] + teams[:(3 * m) % 20]
        players, vmap = [], {}
        for i, v in enumerate(names):
            players.append(f"spice@{variants[v]}:{slots[i]}")
            vmap[f"Team {slots[i].capitalize()}"] = v
        for j, f in enumerate(fillers(20 - len(names), a.fillers)):
            players.append(f"{f}:{slots[len(names) + j]}")
        log_dir = os.path.join(out_dir, f"m{m}")
        tmp = os.path.join(out_dir, "last.jsonl")
        if os.path.exists(tmp):
            os.remove(tmp)
        env = dict(os.environ)
        if skew:
            env["SPICE_CLOCK_SKEW"] = SKEW
        else:
            env.pop("SPICE_CLOCK_SKEW", None)
        cmd = [sys.executable, os.path.join(ROOT, "tools", "match.py"), "--server", a.server, "--ticks", str(a.ticks),
               "--tick-ms", str(a.tick_ms), "--round-s", str(a.round_s), "--map-id", str(map_id),
               "--log-dir", log_dir, "--json-out", tmp, "--players", *players]
        t0 = time.time()
        print(f"[match {m}] map={map_id} skew={skew} start {time.strftime('%H:%M:%S')}", flush=True)
        subprocess.run(cmd, cwd=ROOT, env=env, timeout=3600, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        if not os.path.exists(tmp):
            print(f"[match {m}] no result (aborted?)", flush=True)
            continue
        row = json.loads(open(tmp, encoding="utf-8").read().splitlines()[-1])
        row.update(match=m, map_id=map_id, skew=skew, variants=vmap, minutes=round((time.time() - t0) / 60, 1))
        scores = {e["teamName"]: e["score"] for e in row["lb"]}
        order = sorted(scores, key=lambda t: -scores[t])
        row["metrics"], row["diag"], row["verify"] = {}, {}, {}
        for fn in sorted(os.listdir(log_dir)):
            if not fn.endswith(".jsonl") or ".events." in fn:
                continue
            p = os.path.join(log_dir, fn)
            try:
                an = analyze(p)
                dg = diagnose(p)
            except Exception as e:  # noqa: BLE001
                print(f"  analyze failed {fn}: {e}", flush=True)
                continue
            team = an["team"]
            if team not in vmap:
                continue
            rank = order.index(team) + 1 if team in order else 99
            dg["problems"] = problems(dg, an, rank, len(order))
            row["metrics"][team], row["diag"][team] = an, dg
            vr = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "verify.py"), p, "--json"], cwd=ROOT,
                                capture_output=True, text=True, timeout=300)
            try:
                rep = json.loads(vr.stdout)
                checks = rep[0]["checks"] if isinstance(rep, list) else rep.get("checks", [])
                row["verify"][team] = {s: sum(1 for c in checks if c["status"] == s)
                                       for s in ("OK", "ATENTIE", "PROBLEMA")}
                row["verify"][team]["problema"] = [c.get("check") for c in checks if c["status"] == "PROBLEMA"]
            except (ValueError, KeyError, IndexError, TypeError):
                row["verify"][team] = {"exit": vr.returncode}
        with open(res_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        line = " ".join(f"{vmap.get(t, t.split()[-1])}:{scores[t] // 1000}k" for t in order[:8])
        print(f"[match {m}] {row['minutes']} min  {line}", flush=True)
        report(res_path)


def report(res_path: str) -> None:
    rows = [json.loads(x) for x in open(res_path, encoding="utf-8") if x.strip()]
    lines = [f"# Campaign {os.path.basename(os.path.dirname(res_path))}: {len(rows)} matches", ""]
    per: dict[str, dict[str, list]] = {}
    best_rival: list[float] = []
    for r in rows:
        vm = r["variants"]
        scores = {e["teamName"]: e["score"] for e in r["lb"]}
        order = sorted(scores, key=lambda t: -scores[t])
        # a variant with no decision log never ran (e.g. a key starting with '-' before the --api-key= fix):
        # leave it out instead of counting its untouched starting cash as a result
        live = [t for t in vm if t in scores and t in r["diag"]]
        ours = [scores[t] for t in live]
        mean = statistics.mean(ours) if ours else 1
        rivals = [s for t, s in scores.items() if t not in vm]
        if rivals:
            best_rival.append(max(rivals) / mean)
        for team, v in vm.items():
            if team not in live:
                continue
            p = per.setdefault(v, {})
            p.setdefault("rel", []).append(scores[team] / mean)
            p.setdefault("score", []).append(scores[team])
            p.setdefault("rank", []).append(order.index(team) + 1)
            p.setdefault("best_ours", []).append(1 if scores[team] == max(ours) else 0)
            p.setdefault("beat_all_rivals", []).append(1 if not rivals or scores[team] > max(rivals) else 0)
            p.setdefault("rel_skew" if r.get("skew") else "rel_noskew", []).append(scores[team] / mean)
            mt, dg = r["metrics"].get(team, {}), r["diag"].get(team, {})
            for key in ("auction_spend", "stockout_store_ticks", "wasted_units", "avg_price"):
                if mt.get(key) is not None:
                    p.setdefault(key, []).append(float(mt[key]))
            for key in ("stores_won", "snipe_missed", "lost_reachable", "errors", "overpay_per_win"):
                if key in dg:
                    p.setdefault(key, []).append(float(dg[key]))
            vf = r["verify"].get(team, {})
            p.setdefault("verify_prob", []).append(float(vf.get("PROBLEMA", 0)))
    f = lambda xs: statistics.mean(xs) if xs else float("nan")  # noqa: E731
    lines += ["| variant | n | rel score | rel (skew) | rel (no skew) | avg rank / 20 | best of ours | beat every rival | "
              "stores | auction spend | overpay / win | stockouts | waste | missed snipes | lost below cap | verify PROBLEMA |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in sorted(per, key=lambda v: -f(per[v]["rel"])):
        p = per[v]
        lines.append(f"| {v} | {len(p['rel'])} | {f(p['rel']):.3f} | {f(p.get('rel_skew', [])):.3f} | "
                     f"{f(p.get('rel_noskew', [])):.3f} | {f(p['rank']):.1f} | {100 * f(p['best_ours']):.0f}% | "
                     f"{100 * f(p['beat_all_rivals']):.0f}% | {f(p.get('stores_won', [])):.2f} | "
                     f"{f(p.get('auction_spend', [])):.0f} | {f(p.get('overpay_per_win', [])):.0f} | "
                     f"{f(p.get('stockout_store_ticks', [])):.1f} | "
                     f"{f(p.get('wasted_units', [])):.0f} | {f(p.get('snipe_missed', [])):.2f} | "
                     f"{f(p.get('lost_reachable', [])):.2f} | {f(p.get('verify_prob', [])):.2f} |")
    lines += ["", f"Best rival team / mean of ours: {f(best_rival):.3f} (over {len(best_rival)} matches)", "",
              "## Per match: what went wrong", ""]
    for r in rows:
        vm = r["variants"]
        scores = {e["teamName"]: e["score"] for e in r["lb"]}
        order = sorted(scores, key=lambda t: -scores[t])
        top = order[0]
        lines.append(f"### Match {r['match']} (map {r['map_id']}{', clock skew' if r.get('skew') else ''}): "
                     f"winner {vm.get(top, top)} {scores[top] // 1000}k")
        for team in sorted(vm, key=lambda t: order.index(t) if t in order else 99):
            if team not in r["diag"]:
                lines.append(f"- {vm[team]}: did not run (no decision log), excluded from the stats")
                continue
            dg = r["diag"].get(team, {})
            pr = dg.get("problems") or []
            won = ", ".join(f"{s} ({p // 1000 if p else 0}k)" for s, p in dg.get("won", []))
            vf = r["verify"].get(team, {})
            vp = f" verify PROBLEMA: {vf.get('problema')}" if vf.get("PROBLEMA") else ""
            lines.append(f"- {vm[team]} #{order.index(team) + 1 if team in order else '?'} "
                         f"{scores.get(team, 0) // 1000}k, stores: {won or 'none'}; "
                         f"{'; '.join(pr) if pr else 'no problems'}{vp}")
        lines.append("")
    out = os.path.join(os.path.dirname(res_path), "REPORT.md")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--name", default=time.strftime("c%Y%m%d-%H%M"))
    ap.add_argument("--matches", type=int, default=10)
    ap.add_argument("--maps", type=int, nargs="+", default=[2, 3, 4])
    ap.add_argument("--ticks", type=int, default=300)
    ap.add_argument("--tick-ms", type=int, default=1000)
    ap.add_argument("--round-s", type=int, default=4)
    ap.add_argument("--skew-every", type=int, default=2)
    ap.add_argument("--variants", nargs="+", default=None, metavar="NAME=CONFIG",
                    help="our bots (one per variant); default: the six night1 variants")
    ap.add_argument("--fillers", nargs="+", default=None, metavar="KIND",
                    help="rival bots, cycled to fill 20 teams (match.py kinds, e.g. rival-sniper rival-random)")
    ap.add_argument("--report", default=None, help="only rebuild REPORT.md from this results.jsonl")
    a = ap.parse_args()
    if a.report:
        report(a.report)
    else:
        run(a)


if __name__ == "__main__":
    main()
