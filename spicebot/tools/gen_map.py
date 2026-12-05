"""Generate a random map zip following the organizers' generator settings (config/generation.json):
players x storesPerPlayer stores, ~4 stores per zone, ~21% two-zone stores, duopolies allowed,
supplier capacity = 1.13 x population x demandPerCustomer, prices base +/-20%.

python tools/gen_map.py --players 20 --seed 7 --out maps/map40.zip [--upload http://127.0.0.1:8081]
"""
from __future__ import annotations

import argparse
import io
import os
import random
import zipfile

import requests


def generate(players: int, stores_per_player: int, seed: int, pop_per_player: int = 335,
             dpc: float = 1.66, cap_mult: float = 1.13, base_price: int = 22, n_suppliers: int = 7,
             target_per_zone: int = 4, two_zone_share: float = 0.21) -> dict:
    rnd = random.Random(seed)
    n_stores = players * stores_per_player
    memberships = round(n_stores * (1 + two_zone_share))
    n_zones = max(2, round(memberships / target_per_zone))
    total_pop = players * pop_per_player
    weights = [rnd.uniform(0.63, 1.37) for _ in range(n_zones)]      # +/-37% population variation
    pops = [max(60, round(total_pop * w / sum(weights))) for w in weights]
    stores = [f"Outpost {i + 1:02d}" for i in range(n_stores)]
    rnd.shuffle(stores)
    zone_members: list[list[str]] = [[] for _ in range(n_zones)]
    # every zone gets at least 2 stores (no monopolies); then fill round-robin
    idx = 0
    for z in range(n_zones):
        for _ in range(2):
            zone_members[z].append(stores[idx % n_stores])
            idx += 1
    while idx < n_stores:
        z = min(range(n_zones), key=lambda k: (len(zone_members[k]), rnd.random()))
        zone_members[z].append(stores[idx])
        idx += 1
    # two-zone stores: add a second membership to ~21% of the stores
    extra = round(n_stores * two_zone_share)
    candidates = stores[:]
    rnd.shuffle(candidates)
    added = 0
    for s in candidates:
        if added >= extra:
            break
        own = [z for z in range(n_zones) if s in zone_members[z]]
        options = [z for z in range(n_zones) if s not in zone_members[z] and len(zone_members[z]) < target_per_zone + 1]
        if own and options:
            zone_members[rnd.choice(options)].append(s)
            added += 1
    # shelves sized from the expected customers of each store
    exp_cust = {s: 0.0 for s in stores}
    for z in range(n_zones):
        for s in zone_members[z]:
            exp_cust[s] += pops[z] / len(zone_members[z])
    shelves = {s: int(max(200, min(460, round(exp_cust[s] * dpc * 1.6 / 10) * 10))) for s in stores}
    total_cap = cap_mult * total_pop * dpc
    cw = [rnd.uniform(0.8, 1.2) for _ in range(n_suppliers)]
    prices = sorted(round(base_price * rnd.uniform(0.8, 1.2)) for _ in range(n_suppliers))
    caps = sorted(round(total_cap * w / sum(cw)) for w in cw)        # cheaper suppliers get less capacity
    return {
        "name": f"Generated {n_stores} outposts seed {seed}",
        "zones": [{"name": f"Zone {chr(65 + z) if z < 26 else z}", "population": pops[z], "stores": zone_members[z]}
                  for z in range(n_zones)],
        "stores": [{"name": s, "shelfCapacity": shelves[s]} for s in sorted(stores)],
        "suppliers": [{"name": f"Drill {i + 1}", "productCategory": "PRODUCE", "qualityTier": "STANDARD",
                       "pricePerUnit": prices[i], "capacityPerTick": caps[i]} for i in range(n_suppliers)],
    }


def to_yaml_zip(m: dict) -> bytes:
    def q(s: str) -> str:
        return '"' + s.replace('"', '\\"') + '"'
    zones = "zones:\n" + "".join(
        f"  - name: {q(z['name'])}\n    population: {z['population']}\n    stores:\n" +
        "".join(f"      - {q(s)}\n" for s in z["stores"]) for z in m["zones"])
    stores = "stores:\n" + "".join(f"  - name: {q(s['name'])}\n    shelfCapacity: {s['shelfCapacity']}\n"
                                   for s in m["stores"])
    sups = "suppliers:\n" + "".join(
        f"  - name: {q(s['name'])}\n    productCategory: PRODUCE\n    qualityTier: STANDARD\n"
        f"    pricePerUnit: {s['pricePerUnit']}\n    capacityPerTick: {s['capacityPerTick']}\n" for s in m["suppliers"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("map.yaml", f"name: {q(m['name'])}\ndescription: {q('generated for local testing')}\n")
        zf.writestr("zones.yaml", zones)
        zf.writestr("stores.yaml", stores)
        zf.writestr("suppliers.yaml", sups)
    return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--players", type=int, default=20)
    ap.add_argument("--stores-per-player", type=int, default=2)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="maps/map40.zip")
    ap.add_argument("--upload", help="server URL to upload to (local organizer secret)")
    ap.add_argument("--secret", default="changeme-local")
    a = ap.parse_args()
    m = generate(a.players, a.stores_per_player, a.seed)
    data = to_yaml_zip(m)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "wb") as f:
        f.write(data)
    sizes = [len(z["stores"]) for z in m["zones"]]
    print(f"{m['name']}: {len(m['zones'])} zones (stores/zone {sorted(sizes)}), {len(m['stores'])} stores, "
          f"pop {sum(z['population'] for z in m['zones'])}, suppliers {[(s['pricePerUnit'], s['capacityPerTick']) for s in m['suppliers']]}")
    if a.upload:
        r = requests.post(a.upload.rstrip("/") + "/admin/map/upload", headers={"X-Admin-Secret": a.secret},
                          files={"file": ("map.zip", data, "application/zip")}, timeout=30)
        print("upload", r.status_code, r.text[:200])


if __name__ == "__main__":
    main()
