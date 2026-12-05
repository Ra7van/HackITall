"""Simple rival archetypes for local testing.

  reference : mimics the bundled naive bot (30% of cash on the first store it sees, 1 store,
              10 units/tick for 20 ticks at the first supplier, price = 1.2 x supplier price)
  aggressive: two stores (late bids), big supply, price fixed low (1.35 x avg wholesale)
  coop      : two stores (late bids), demand-sized supply, price at the static optimum (k=3)
"""
from __future__ import annotations

import argparse
import os
import queue
import sys
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from spicebot.transport import RestClient, SseClient  # noqa: E402


class Arch:
    def __init__(self, rest: RestClient, me: str, mode: str) -> None:
        self.rest, self.me, self.mode = rest, me, mode
        self.bid_rounds: set[int] = set()
        self.priced: set[int] = set()
        self.last_contract_tick = -100
        self.sups: list[dict] = []
        self.dur = 8

    def mine(self) -> list[dict]:
        st = self.rest.get("/game/state").data
        return [s for s in st["stores"] if s["owner"] == self.me]

    def on_auction(self, data: dict) -> None:
        if data.get("status") != "OPEN":
            return
        rid = int(data["roundId"])
        if data.get("currentLeader") == self.me or rid in self.bid_rounds:
            return
        if self.mode == "reference":
            if self.bid_rounds:
                return
        elif len(self.mine()) >= 2:
            return
        bal = self.rest.get("/teams/me").data["balance"]
        frac = 0.3 if self.mode == "reference" else 0.35
        if self.mode != "reference":
            end = data["endsAtEpochMs"] / 1000.0
            delay = end - time.time() - 0.8
            if delay > 0:
                time.sleep(delay)
        amt = max(int(bal * frac), int(data.get("currentHighBid") or 0) + 1)
        self.rest.bid(rid, amt)
        self.bid_rounds.add(rid)

    def on_tick(self, data: dict) -> None:
        if data.get("phase") != "PLAYING":
            return
        t = int(data["tick"])
        mine = self.mine()
        if not self.sups:
            self.sups = self.rest.get("/suppliers").data
        avgw = sum(s["pricePerUnit"] for s in self.sups) / len(self.sups)
        cmin = min(s["pricePerUnit"] for s in self.sups)
        for s in mine:
            if s["id"] in self.priced:
                continue
            if self.mode == "reference":
                p = int(self.sups[0]["pricePerUnit"] * 1.2)
            elif self.mode == "aggressive":
                p = int(avgw * 1.35)
            else:
                p = int((3 * avgw + cmin) / 2)
            self.rest.put(f"/stores/{s['id']}/pricing",
                          {"productCategory": "PRODUCE", "qualityTier": "STANDARD", "price": p})
            self.priced.add(s["id"])
        if self.mode == "reference":
            if mine and t - self.last_contract_tick >= 20:
                self.rest.post("/contracts", {"supplierId": self.sups[0]["id"], "storeId": mine[0]["id"],
                                              "quantityPerTick": 10, "offeredPrice": self.sups[0]["pricePerUnit"],
                                              "durationTicks": 20})
                self.last_contract_tick = t
            return
        dur = self.dur
        if t - self.last_contract_tick >= dur - 1:
            cheap = sorted(self.rest.get("/suppliers").data, key=lambda x: x["pricePerUnit"])
            for s in mine:
                qty = 150 if self.mode == "aggressive" else 90
                for sp in cheap:
                    if sp["capacityPerTick"] - sp["usedCapacity"] >= qty:
                        r = self.rest.post("/contracts", {"supplierId": sp["id"], "storeId": s["id"],
                                                          "quantityPerTick": qty, "offeredPrice": sp["pricePerUnit"],
                                                          "durationTicks": dur})
                        if not r.ok:
                            print("contract failed", r.status, r.message, flush=True)
                            import re
                            m = re.search(r"limit of (\d+)", r.message or "")
                            if m:
                                self.dur = int(m.group(1))
                                self.last_contract_tick = -100
                                return
                        break
            self.last_contract_tick = t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--mode", default="reference")
    a = ap.parse_args()
    rest = RestClient(a.server, a.api_key)
    me = rest.get("/teams/me").data["teamName"]
    q: "queue.Queue" = queue.Queue()
    SseClient(a.server, a.api_key, q).start()
    arch = Arch(rest, me, a.mode)
    while True:
        try:
            name, data, _ = q.get(timeout=0.2)
        except queue.Empty:
            continue
        try:
            if name == "auction":
                arch.on_auction(data)
            elif name == "tick":
                arch.on_tick(data)
        except Exception:  # noqa: BLE001
            traceback.print_exc()


if __name__ == "__main__":
    main()
