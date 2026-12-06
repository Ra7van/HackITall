"""Run one local match on a LOCAL practice server (uses the local organizer secret).

Example:
  python tools/match.py --server http://127.0.0.1:8081 --ticks 120 --tick-ms 500 \
      --players spice:alpha spice:beta reference:gamma aggressive:delta coop:epsilon
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

import requests

KEYS = {
    "alpha": "alpha-key-0000000100000000000000", "beta": "beta-key-00000000200000000000000",
    "gamma": "gamma-key-0000000300000000000000", "delta": "delta-key-0000000400000000000000",
    "epsilon": "epsilon-key-00000050000000000000", "zeta": "zeta-key-00000006000000000000000",
    "eta": "eta-key-000000007000000000000000", "theta": "theta-key-0000000800000000000000",
}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_extra_keys = os.path.join(ROOT, "keys_local.json")
if os.path.exists(_extra_keys):
    KEYS.update(json.load(open(_extra_keys, encoding="utf-8")))


def admin(server, secret, method, path, body=None):
    r = requests.request(method, server + path, headers={"X-Admin-Secret": secret}, json=body, timeout=15)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r.text


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--secret", default="changeme-local")
    ap.add_argument("--ticks", type=int, default=120)
    ap.add_argument("--tick-ms", type=int, default=500)
    ap.add_argument("--round-s", type=int, default=2)
    ap.add_argument("--balance", type=int, default=100000)
    ap.add_argument("--players", nargs="+", required=True, help="kind:team  kind in spice|ext|reference|aggressive|coop|spice@cfg.json|rival-<mode>[@params.json]")
    ap.add_argument("--log-dir", default=os.path.join(ROOT, "logs"))
    ap.add_argument("--extra", default="{}", help="extra JSON fields for game/init")
    ap.add_argument("--json-out", default=None, help="append a JSON result line here")
    ap.add_argument("--map-id", type=int, default=None, help="map id (default: Default map)")
    ap.add_argument("--start-delay", type=float, default=4.0, help="seconds between launching bots and the auction")
    a = ap.parse_args()

    st, teams = admin(a.server, a.secret, "GET", "/admin/teams")
    by_name = {t["name"].split()[-1].lower(): t["id"] for t in teams}
    roster = []
    plan = []
    for p in a.players:
        kind, team = p.split(":")
        roster.append(by_name[team])
        plan.append((kind, team))
    st, cancel = admin(a.server, a.secret, "GET", "/admin/status")
    body = {"name": f"local-{int(time.time())}", "tickIntervalMs": a.tick_ms, "playingTicks": a.ticks,
            "auctionRoundDurationSeconds": a.round_s, "startingBalance": a.balance,
            "participatingTeamIds": roster, "mapId": a.map_id}
    body.update(json.loads(a.extra))
    st, res = admin(a.server, a.secret, "POST", "/admin/game/init", body)
    for _attempt in range(12):
        if not (st == 409 and "still active" in str(res)):
            break
        # a previous (aborted) game is still running on the local server: cancel it, then retry
        import re as _re
        m = _re.search(r"Game (\d+)", str(res))
        if m:
            admin(a.server, a.secret, "POST", f"/admin/game/{m.group(1)}/cancel")
        time.sleep(5)
        st, res = admin(a.server, a.secret, "POST", "/admin/game/init", body)
    if st >= 300:
        print("init failed", st, res)
        sys.exit(1)
    gid = res.get("gameId") or res.get("id")
    st, res = admin(a.server, a.secret, "POST", f"/admin/game/{gid}/publish")
    if st >= 300:
        # an older game may still be active: reset and retry
        admin(a.server, a.secret, "POST", "/admin/reset")
        st, res = admin(a.server, a.secret, "POST", f"/admin/game/{gid}/publish")
        if st >= 300:
            print("publish failed", st, res)
            sys.exit(1)
    procs = []
    os.makedirs(a.log_dir, exist_ok=True)
    for kind, team in plan:
        key = KEYS[team]
        out = open(os.path.join(a.log_dir, f"proc_{team}.log"), "w")
        if kind == "ext":
            continue   # already running elsewhere (persistent bot)
        if kind.startswith("spice"):
            cmd = [sys.executable, "-u", "-m", "spicebot", "--server", a.server, f"--api-key={key}",
                   "--log-dir", a.log_dir, "--label", team]
            if "@" in kind:
                cmd += ["--config", kind.split("@", 1)[1]]
        elif kind.startswith("rival-"):
            # rival-<mode>[@params.json]  (tools/rivals.py)
            mode, _, pfile = kind[len("rival-"):].partition("@")
            cmd = [sys.executable, "-u", os.path.join(ROOT, "tools", "rivals.py"), "--server", a.server,
                   f"--api-key={key}", "--mode", mode]
            if pfile:
                cmd += ["--params", open(pfile, encoding="utf-8").read()]
        else:
            cmd = [sys.executable, "-u", os.path.join(ROOT, "tools", "archetype.py"), "--server", a.server,
                   f"--api-key={key}", "--mode", kind]
        procs.append(subprocess.Popen(cmd, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT))
    time.sleep(a.start_delay)
    st, res = admin(a.server, a.secret, "POST", f"/admin/game/{gid}/start-auction")
    print("start-auction", st, str(res)[:200])
    t0 = time.time()
    try:
        while True:
            time.sleep(2)
            r = requests.get(a.server + "/game/state", headers={"X-Api-Key": KEYS[plan[0][1]]}, timeout=10).json()
            if r["phase"] == "FINISHED":
                break
            if time.time() - t0 > 3600:
                break
        time.sleep(1)
        lb = requests.get(a.server + "/leaderboard", headers={"X-Api-Key": KEYS[plan[0][1]]}, timeout=10).json()
        kinds = {f"Team {t.capitalize()}": k for k, t in plan}
        print(f"\n=== RESULT ({a.ticks} ticks) ===")
        for e in lb:
            print(f"{e['teamName']:14s} {kinds.get(e['teamName'], '?'):12s} score={e['score']:>9} "
                  f"balance={e['balance']:>9} revenue={e['totalRevenue']:>9} {e.get('classificationStatus') or ''}")
        st, gs = 0, requests.get(a.server + "/game/state", headers={"X-Api-Key": KEYS[plan[0][1]]}, timeout=10).json()
        owners = {}
        for s in gs["stores"]:
            if s["owner"]:
                owners.setdefault(s["owner"], []).append(s["name"])
        for k, v in owners.items():
            print(f"  {k}: {v}")
        if a.json_out:
            with open(a.json_out, "a", encoding="utf-8") as jf:
                jf.write(json.dumps({"ticks": a.ticks, "kinds": kinds, "lb": lb, "owners": owners,
                                     "log_dir": a.log_dir}) + "\n")
    finally:
        for p in procs:
            p.terminate()


if __name__ == "__main__":
    main()
