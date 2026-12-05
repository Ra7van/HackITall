"""Prepare a fresh LOCAL server for tools/campaign.py: 20 teams and 3 generated 40-outpost maps.

python3 tools/local_setup.py [--server http://127.0.0.1:8081]

- creates the 12 extra teams (iota ... upsilon) if missing and writes their keys to keys_local.json
  (git-ignored; a local server keeps everything in memory, so run this again after every server restart);
- uploads 3 different 40-outpost maps (different shelf rules, prices and populations);
- prints the campaign command with the right map ids.
Local server only (uses the local organizer secret). Never point this at the competition server.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXTRA = ["iota", "kappa", "lambda", "mu", "nu", "xi", "omicron", "pi", "rho", "sigma", "tau", "upsilon"]
MAPS = [  # seed, shelf mode, base price, population per player
    (11, "zone", 22, 335),
    (23, "split", 40, 335),
    (37, "random", 22, 450),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="http://127.0.0.1:8081")
    ap.add_argument("--secret", default="changeme-local")
    a = ap.parse_args()
    if not any(h in a.server for h in ("127.0.0.1", "localhost")):
        sys.exit("local servers only")
    H = {"X-Admin-Secret": a.secret}
    teams = requests.get(a.server + "/admin/teams", headers=H, timeout=10).json()
    have = {t["name"].split()[-1].lower(): t["id"] for t in teams}
    missing = [n for n in EXTRA if n not in have]
    if missing:
        r = requests.post(a.server + "/admin/teams/named-bulk", headers=H, timeout=15,
                          json={"names": [f"Team {n.capitalize()}" for n in missing]})
        r.raise_for_status()
        teams = requests.get(a.server + "/admin/teams", headers=H, timeout=10).json()
        have = {t["name"].split()[-1].lower(): t["id"] for t in teams}
    keys = {}
    for n in EXTRA:
        r = requests.post(a.server + f"/admin/teams/{have[n]}/reset-key", headers=H, timeout=10)
        r.raise_for_status()
        keys[n] = r.json().get("apiKey") or r.json().get("key")
    with open(os.path.join(ROOT, "keys_local.json"), "w", encoding="utf-8") as f:
        json.dump(keys, f, indent=1)
    print(f"teams: {len(have)} on the server, keys for {len(keys)} extra teams in keys_local.json")

    existing = {m["name"]: m["id"] for m in requests.get(a.server + "/admin/maps", headers=H, timeout=10).json()}
    ids = []
    os.makedirs(os.path.join(ROOT, "maps"), exist_ok=True)
    for seed, shelf, price, pop in MAPS:
        name = f"Generated 40 outposts seed {seed} shelf {shelf} price {price} pop {pop}"
        if name in existing:
            ids.append(existing[name])
            continue
        out = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "gen_map.py"), "--players", "20",
                              "--seed", str(seed), "--shelf-mode", shelf, "--base-price", str(price),
                              "--pop-per-player", str(pop), "--out", os.path.join(ROOT, "maps", f"m{seed}.zip"),
                              "--upload", a.server, "--secret", a.secret],
                             cwd=ROOT, capture_output=True, text=True, check=True).stdout
        ids.append(json.loads(out.strip().splitlines()[-1].split(" ", 2)[2])["mapId"])
    print(f"maps: {ids}")
    print("\nnext:\n  caffeinate -is python3 -u tools/campaign.py --name night1 --matches 40 --maps "
          + " ".join(map(str, ids)))


if __name__ == "__main__":
    main()
