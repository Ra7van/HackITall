"""Strategies A and B through the real AuctionEngine.decide (helpers alone missed cap and ordering bugs)."""
import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine
from spicebot.config import BotConfig
from spicebot.estimators import Estimators, RuleParams
from spicebot.state import StoreInfo, SupplierInfo, World, ZoneInfo


def make_world(cap=2, shelf=None, zones_of=None):
    """12 outposts, 6 zones of 1000 people. Outposts 1 and 2 serve two zones each; 3..12 one zone each."""
    w = World()
    w.team_name = "us"
    w.auction_settings = {"startingBalance": 100_000, "maxStoresPerTeam": cap, "minBid": 1, "roundDurationSeconds": 10}
    for z in range(1, 7):
        w.zones[z] = ZoneInfo(id=z, name=f"z{z}", pop=1000)
    zmap = zones_of or {1: [1, 2], 2: [3, 4], **{s: [(s - 3) % 6 + 1] for s in range(3, 13)}}
    for s in range(1, 13):
        st = StoreInfo(id=s, name=f"s{s}", shelf=(shelf or {}).get(s, 250), zones=list(zmap.get(s, [])))
        for z in st.zones:
            w.zones[z].store_ids.append(s)
        w.stores[s] = st
        w.store_by_name[st.name] = s
    w.suppliers = {1: SupplierInfo(id=1, name="a", price=20, capacity=10_000, used=0)}
    w.balance = 100_000
    return w


def engine(w, **cfg):
    c = BotConfig(**cfg)
    est = Estimators(RuleParams(k=c.assumed_k, dpc=c.assumed_dpc), w, c)
    logs = []
    e = AuctionEngine(w, est, c, SimpleNamespace(get=lambda *a, **k: SimpleNamespace(ok=False)),
                      lambda kind, **kw: logs.append((kind, kw)))
    e.balances = {f"t{i}": 100_000 for i in range(11)}
    e.balances["us"] = w.balance
    e.participants = list(e.balances)
    e.logs = logs
    return e


def ev(rid, sid):
    return {"roundId": rid, "storeName": f"s{sid}", "endsAtEpochMs": 10_000.0}


def last(e, kind):
    return [kw for k, kw in e.logs if k == kind][-1]


A = dict(value_ppo=True, big_store_budget=True, keep_big_slot=True, reserve_v2=True)
B = dict(value_ppo=True, pair_planner=True, reserve_v2=True)


class StrategyA(unittest.TestCase):
    def test_big_outpost_cap_at_most_85_percent_of_free(self):
        w = make_world()
        w.stores[5].owner = "us"                       # one ordinary outpost held, need 1
        w.balance = 70_000
        e = engine(w, **A)
        plan = e.decide(ev(1, 1))
        self.assertIsNotNone(plan)
        self.assertLessEqual(plan.cap, int(0.85 * last(e, "auction_plan")["free"]))

    def test_waits_for_big_even_if_patience_would_skip_it(self):
        w = make_world(shelf={2: 8})                  # 2-zone outpost 2 sells little: low value
        w.stores[5].owner = "us"
        e = engine(w, **A)
        self.assertIsNotNone(e.decide(ev(1, 2)))      # A held a slot for it, so it must bid

    def test_single_slot_server_never_holds_the_only_slot(self):
        w = make_world(cap=1)
        e = engine(w, **A)
        e.decide(ev(1, 6))
        self.assertNotIn("keep_big_slot", [kw.get("reason") for k, kw in e.logs if k == "auction_skip"])


class StrategyB(unittest.TestCase):
    def test_cheap_partner_leaves_room_for_the_big_one(self):
        # outpost 1 serves zones 5+6 (ppo 1000, prior 55k); target pair = {1, 7} with 7 cheap (ppo 500, 10k)
        w = make_world(zones_of={1: [5, 6], 2: [3, 4], **{s: [(s - 3) % 6 + 1] for s in range(3, 13)}})
        e = engine(w, **B)
        plan = e.decide(ev(1, 7))
        self.assertIsNotNone(plan)
        free = last(e, "auction_plan")["free"]
        big = e._expected_price(1, 100_000)
        mine = e._expected_price(7, 100_000)
        self.assertLessEqual(plan.cap, max(int(mine * 1.15), free - big))

    def test_unknown_outpost_not_skipped_as_out_of_plan(self):
        w = make_world(zones_of={1: [1, 2], 2: [3, 4], **{s: [(s - 3) % 6 + 1] for s in range(3, 12)}})  # 12: no zones
        e = engine(w, **B)
        e.decide(ev(1, 12))
        self.assertNotIn("not_in_plan", [kw.get("reason") for k, kw in e.logs if k == "auction_skip"])


if __name__ == "__main__":
    unittest.main()
