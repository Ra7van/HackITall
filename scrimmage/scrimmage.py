"""Organizer tool for a practice match: guest teams + our house bots on our practice server.

  python scrimmage.py setup --guests "Echipa A" "Echipa B" "Echipa C" --bots 9
  python scrimmage.py run   --ticks 300            # one game; repeat for more games
  python scrimmage.py status

Server URL comes from server_url.txt (written by start_server.ps1), the organizer secret
from admin_secret.txt. Team keys are stored in keys.json (keep private; give each guest only
its own card from cards/).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.join(HERE, "..", "spicebot")
KEYS = os.path.join(HERE, "keys.json")
SPECTATOR_KEY = "spectator00000000000000000000000"   # public local demo key: read-only


def server_url(args) -> str:
    if getattr(args, "server", None):
        return args.server.rstrip("/")
    with open(os.path.join(HERE, "server_url.txt"), encoding="ascii") as f:
        return f.read().strip().rstrip("/")


def secret(args) -> str:
    if getattr(args, "secret", None):
        return args.secret
    with open(os.path.join(HERE, "admin_secret.txt"), encoding="ascii") as f:
        return f.read().strip()


def admin(args, method, path, body=None):
    r = requests.request(method, server_url(args) + path, headers={"X-Admin-Secret": secret(args)},
                         json=body, timeout=20)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, r.text


def cmd_setup(args) -> None:
    names = list(args.guests) + [f"House Bot {i + 1}" for i in range(args.bots)]
    st, res = admin(args, "POST", "/admin/teams/named-bulk", {"names": names})
    if st >= 300:
        sys.exit(f"team creation failed: {st} {res}")
    created = {t["name"]: {"id": t["id"], "key": t["apiKey"]} for t in res}
    data = {"guests": {n: created[n] for n in args.guests},
            "bots": {n: created[n] for n in names if n.startswith("House Bot")}}
    with open(KEYS, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.makedirs(os.path.join(HERE, "cards"), exist_ok=True)
    url = server_url(args)
    for n, v in data["guests"].items():
        safe = "".join(c if c.isalnum() else "_" for c in n)
        with open(os.path.join(HERE, "cards", f"{safe}.txt"), "w", encoding="utf-8") as f:
            f.write(f"Echipa: {n}\nServer: {url}\nX-Api-Key: {v['key']}\n"
                    f"Spectator (doar vizualizare): {url}/player/index.html  cheie {SPECTATOR_KEY}\n")
    print(f"created {len(args.guests)} guest teams and {args.bots} house bots; keys -> keys.json, cards -> cards/")


def load_keys() -> dict:
    with open(KEYS, encoding="utf-8") as f:
        return json.load(f)


def lobby(args) -> dict:
    st, res = admin(args, "GET", "/admin/lobby")
    return res if isinstance(res, dict) else {}


def cmd_status(args) -> None:
    lb = lobby(args)
    for t in lb.get("teams", []):
        print(f"{t['name']:28s} active={t.get('active')} connected={t.get('connected')} stores={t.get('stores')}")
    st, gs = 0, requests.get(server_url(args) + "/game/state", headers={"X-Api-Key": SPECTATOR_KEY}, timeout=10).json()
    print("phase", gs.get("phase"), "tick", gs.get("tick"), "game", gs.get("gameName"))


def cmd_run(args) -> None:
    keys = load_keys()
    guests, bots = keys["guests"], keys["bots"]
    roster = [v["id"] for v in guests.values()] + [v["id"] for v in bots.values()]
    body = {"name": args.name or f"practice-{time.strftime('%H%M%S')}", "tickIntervalMs": args.tick_ms,
            "playingTicks": args.ticks, "auctionRoundDurationSeconds": args.round_s,
            "startingBalance": args.balance, "participatingTeamIds": roster, "mapId": None}
    st, res = admin(args, "POST", "/admin/game/init", body)
    if st == 409 and "still active" in str(res):
        import re
        m = re.search(r"Game (\d+)", str(res))
        if m:
            admin(args, "POST", f"/admin/game/{m.group(1)}/cancel")
            st, res = admin(args, "POST", "/admin/game/init", body)
    if st >= 300:
        sys.exit(f"init failed: {st} {res}")
    gid = res.get("gameId") or res.get("id")
    st, res = admin(args, "POST", f"/admin/game/{gid}/publish")
    if st >= 300:
        sys.exit(f"publish failed: {st} {res}")
    print(f"game {gid} published (LOBBY). Guests can connect now.")

    log_dir = os.path.join(HERE, "logs", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(log_dir, exist_ok=True)
    procs = []
    url = server_url(args)
    for name, v in bots.items():
        out = open(os.path.join(log_dir, f"{name.replace(' ', '_')}.out"), "w")
        cmd = [sys.executable, "-u", "-m", "spicebot", "--server", url, f"--api-key={v['key']}",
               "--log-dir", log_dir, "--label", name.replace(" ", "_")]
        if args.config:
            cmd += ["--config", os.path.abspath(args.config)]
        procs.append(subprocess.Popen(cmd, cwd=BOT_DIR, stdout=out, stderr=subprocess.STDOUT))
    print(f"{len(procs)} house bots started; logs in {log_dir}")

    try:
        guest_names = set(guests)
        deadline = time.time() + args.wait_s
        while True:
            lb = {t["name"]: t for t in lobby(args).get("teams", [])}
            ready = [n for n in guest_names if lb.get(n, {}).get("connected")]
            bots_ready = sum(1 for n in bots if lb.get(n, {}).get("connected"))
            print(f"\rguests connected {len(ready)}/{len(guest_names)}  bots {bots_ready}/{len(bots)}   ", end="",
                  flush=True)
            if len(ready) == len(guest_names) and bots_ready == len(bots):
                break
            if time.time() > deadline:
                print(f"\nwaited {args.wait_s}s; missing: {sorted(guest_names - set(ready))}")
                break
            time.sleep(3)
        if not args.auto_start:
            input("\nPress Enter to START THE AUCTION ... ")
        st, res = admin(args, "POST", f"/admin/game/{gid}/start-auction")
        print(f"\nauction started ({st})")
        while True:
            time.sleep(5)
            gs = requests.get(url + "/game/state", headers={"X-Api-Key": SPECTATOR_KEY}, timeout=10).json()
            print(f"\rphase {gs['phase']:9s} tick {gs['tick']:>5}   ", end="", flush=True)
            if gs["phase"] == "FINISHED":
                break
        time.sleep(1)
        lb = requests.get(url + "/leaderboard", headers={"X-Api-Key": SPECTATOR_KEY}, timeout=10).json()
        print("\n\n=== FINAL ===")
        for i, e in enumerate(lb, 1):
            tag = "GUEST" if e["teamName"] in guests else "bot"
            print(f"{i:2d}. {e['teamName']:28s} {tag:5s} score={e['score']:>10} {e.get('classificationStatus') or ''}")
        with open(os.path.join(log_dir, "final.json"), "w", encoding="utf-8") as f:
            json.dump(lb, f, indent=1)
    finally:
        for p in procs:
            p.terminate()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server")
    ap.add_argument("--secret")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--guests", nargs="+", required=True)
    s.add_argument("--bots", type=int, default=9)
    r = sub.add_parser("run")
    r.add_argument("--ticks", type=int, default=300)
    r.add_argument("--tick-ms", type=int, default=2000)
    r.add_argument("--round-s", type=int, default=10)
    r.add_argument("--balance", type=int, default=100000)
    r.add_argument("--name")
    r.add_argument("--config", help="spicebot config for the house bots")
    r.add_argument("--wait-s", type=int, default=600, help="max wait for everyone to connect")
    r.add_argument("--auto-start", action="store_true", help="start the auction without pressing Enter")
    sub.add_parser("status")
    a = ap.parse_args()
    {"setup": cmd_setup, "run": cmd_run, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
