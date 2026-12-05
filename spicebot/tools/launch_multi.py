"""Start several spicebot processes against one server, keys read from a JSON file (never on the command line).

python tools/launch_multi.py --server http://HOST:8080 --keys-file keys_trial.json --log-dir logs/trial \
    --assign "Team B 1=configs/trial_actual.json" "Team B 2=configs/trial_curq.json"
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--keys-file", required=True)
    ap.add_argument("--log-dir", required=True)
    ap.add_argument("--assign", nargs="+", required=True, help='"Team name=config.json"')
    ap.add_argument("--record-raw", action="store_true", help="also keep every raw stream event")
    ap.add_argument("--recorder", action="store_true",
                    help="also start tools/recorder.py (REST only, with the first team's key) to record public data")
    a = ap.parse_args()
    keys = json.load(open(os.path.join(ROOT, a.keys_file), encoding="utf-8"))
    os.makedirs(os.path.join(ROOT, a.log_dir), exist_ok=True)
    pid_file = os.path.join(ROOT, a.log_dir, "pids.json")
    pids = json.load(open(pid_file, encoding="utf-8")) if os.path.exists(pid_file) else {}
    for item in a.assign:
        team, cfg = item.split("=", 1)
        label = team.replace(" ", "_")
        env = dict(os.environ, SPICE_API_KEY=keys[team])
        out = open(os.path.join(ROOT, a.log_dir, f"proc_{label}.log"), "w")
        p = subprocess.Popen([sys.executable, "-u", "-m", "spicebot", "--server", a.server, "--config", cfg,
                              "--log-dir", a.log_dir, "--label", label] + (["--record-raw"] if a.record_raw else []),
                             cwd=ROOT, env=env,
                             stdout=out, stderr=subprocess.STDOUT)
        pids[team] = {"pid": p.pid, "config": cfg}
        print(f"started {team} ({cfg}) pid {p.pid}")
    if a.recorder:
        first = a.assign[0].split("=", 1)[0]
        env = dict(os.environ, SPICE_API_KEY=keys[first])
        out = open(os.path.join(ROOT, a.log_dir, "recorder.out"), "w")
        p = subprocess.Popen([sys.executable, "-u", os.path.join(ROOT, "tools", "recorder.py"), "--server", a.server,
                              "--bot-logs", a.log_dir], cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
        pids["recorder"] = {"pid": p.pid, "key_of": first}
        print(f"started recorder (REST only, key of {first}) pid {p.pid}")
    json.dump(pids, open(pid_file, "w"), indent=1)


if __name__ == "__main__":
    main()
