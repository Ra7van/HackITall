"""Fault injection during a local match.

  * stream takeover: at --intrude-tick open a second SSE stream with --intrude-team's key for
    --intrude-secs (what happens if someone opens the Player Console with our key)
  * crash/restart:   runs --restart-team's bot itself, kills it at --kill-tick, restarts after --down-secs

Use together with match.py, giving the restarted team as ext:<team>.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.match import KEYS  # noqa: E402

SPECTATOR = "spectator00000000000000000000000"


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def start_bot(server: str, team: str, log_dir: str, label: str) -> subprocess.Popen:
    out = open(os.path.join(log_dir, f"proc_{label}.log"), "w")
    return subprocess.Popen([sys.executable, "-u", "-m", "spicebot", "--server", server, f"--api-key={KEYS[team]}",
                             "--log-dir", log_dir, "--label", label], cwd=ROOT, stdout=out, stderr=subprocess.STDOUT)


def intrude(server: str, key: str, secs: float) -> None:
    try:
        with requests.get(server + "/stream", headers={"X-Api-Key": key, "Accept": "text/event-stream"},
                          stream=True, timeout=(5, secs + 5)) as r:
            log(f"intruder stream opened: {r.status_code}")
            t_end = time.time() + secs
            for _ in r.iter_lines(chunk_size=1):
                if time.time() > t_end:
                    break
    except requests.RequestException as e:
        log(f"intruder stream ended: {e}")
    log("intruder stream closed")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--log-dir", required=True)
    ap.add_argument("--intrude-team")
    ap.add_argument("--intrude-tick", type=int, default=40)
    ap.add_argument("--intrude-secs", type=float, default=15)
    ap.add_argument("--restart-team")
    ap.add_argument("--kill-tick", type=int, default=80)
    ap.add_argument("--down-secs", type=float, default=10)
    a = ap.parse_args()
    os.makedirs(a.log_dir, exist_ok=True)
    proc = start_bot(a.server, a.restart_team, a.log_dir, a.restart_team) if a.restart_team else None
    intruded = killed = False
    events = []
    seen_playing = False
    while True:
        try:
            gs = requests.get(a.server + "/game/state", headers={"X-Api-Key": SPECTATOR}, timeout=5).json()
        except requests.RequestException:
            time.sleep(1)
            continue
        phase, tick = gs.get("phase"), int(gs.get("tick") or 0)
        seen_playing = seen_playing or phase == "PLAYING"
        if phase == "PLAYING" and a.intrude_team and not intruded and tick >= a.intrude_tick:
            intruded = True
            events.append({"event": "intrude", "team": a.intrude_team, "tick": tick, "t": time.time()})
            threading.Thread(target=intrude, args=(a.server, KEYS[a.intrude_team], a.intrude_secs), daemon=True).start()
        if phase == "PLAYING" and proc and not killed and tick >= a.kill_tick:
            killed = True
            proc.kill()
            log(f"killed {a.restart_team} bot at tick {tick}")
            events.append({"event": "kill", "team": a.restart_team, "tick": tick, "t": time.time()})
            time.sleep(a.down_secs)
            proc = start_bot(a.server, a.restart_team, a.log_dir, f"{a.restart_team}_restart")
            t2 = int(requests.get(a.server + "/game/state", headers={"X-Api-Key": SPECTATOR}, timeout=5).json()["tick"])
            log(f"restarted {a.restart_team} bot at tick {t2}")
            events.append({"event": "restart", "team": a.restart_team, "tick": t2, "t": time.time()})
        if phase == "FINISHED" and seen_playing:
            break
        time.sleep(1)
    with open(os.path.join(a.log_dir, "chaos_events.json"), "w", encoding="utf-8") as f:
        json.dump(events, f, indent=1)
    if proc:
        time.sleep(3)
        proc.terminate()
    log("chaos done")


if __name__ == "__main__":
    main()
