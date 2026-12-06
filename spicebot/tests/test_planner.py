import os
import tempfile
import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine
from spicebot.config import BotConfig
from spicebot.planner import best_target, expected_price_frac


class ExpectedPrice(unittest.TestCase):
    def test_prior_without_history(self):
        self.assertEqual(expected_price_frac(0.95, [], 0.55, 5, 0.15), 0.55)

    def test_neighbours_median(self):
        hist = [(0.9, 0.6), (0.92, 0.7), (0.88, 0.5), (0.2, 0.05), (0.91, 0.65), (0.89, 0.55)]
        self.assertEqual(expected_price_frac(0.9, hist, 0.55, 5, 0.15), 0.6)

    def test_far_points_ignored(self):
        hist = [(0.1, 0.02), (0.15, 0.03), (0.2, 0.05)]
        self.assertEqual(expected_price_frac(0.9, hist, 0.55, 5, 0.15), 0.55)


class BestTarget(unittest.TestCase):
    def test_best_pair_respects_budget_and_share(self):
        c = {1: (900, 60_000), 2: (500, 10_000), 3: (450, 5_000), 4: (950, 95_000)}
        self.assertEqual(best_target(c, free=80_000, slots=2, max_share=0.85), {1, 2})   # 4: 95k > 68k

    def test_pair_over_budget_falls_to_cheaper_pair(self):
        c = {1: (900, 60_000), 2: (500, 30_000), 3: (450, 5_000)}
        self.assertEqual(best_target(c, 75_000, 2, 0.85), {1, 3})   # 1+2 = 90k > 75k

    def test_single_slot(self):
        self.assertEqual(best_target({1: (900, 60_000), 2: (500, 10_000)}, 30_000, 1, 0.85), {2})

    def test_one_candidate_with_two_slots(self):
        self.assertEqual(best_target({1: (900, 10_000)}, 30_000, 2, 0.85), {1})

    def test_nothing_fits(self):
        self.assertEqual(best_target({1: (900, 60_000)}, 10_000, 1, 0.85), set())


def engine(stores, zones, pending=(), **cfg):
    e = AuctionEngine.__new__(AuctionEngine)
    e.cfg = BotConfig(pair_planner=True, value_ppo=True, **cfg)
    members = {z: [s for s, zs in stores.items() if z in zs] for z in zones}
    e.w = SimpleNamespace(stores={s: SimpleNamespace(zones=list(zs), shelf=10_000, owner=None) for s, zs in stores.items()},
                          zones={z: SimpleNamespace(pop=p, store_ids=members[z]) for z, p in zones.items()},
                          store_by_name={f"s{s}": s for s in stores}, team_name="us",
                          c_min=10, balance=100_000, auction_settings={"startingBalance": 100_000, "minBid": 1})
    e.est = SimpleNamespace(reservation=100.0, dpc=1.0)
    e.big_prices, e._big_prices_other, e.price_hist, e.price_hist_game = [], [], [], []
    e._consensus_score = lambda sid: 0.5
    e._pending_store_ids = lambda sid: set(pending) - {sid}
    return e


# 1, 2: ordinary (zone 1); 3: 2-zone; 4: ordinary (zone 2)
MAP = ({1: [1], 2: [1], 3: [1, 2], 4: [2]}, {1: 600, 2: 400})


class PlannerInEngine(unittest.TestCase):
    def test_early_auction_plans_big_plus_cheap(self):
        e = engine(*MAP, pending=[2, 3, 4])
        mv = {1: 200.0, 2: 200.0, 3: 400.0, 4: 200.0}
        in_plan, price, partner = e._pair_plan(3, mv, need=2, free=80_000, b0=100_000)
        self.assertTrue(in_plan)
        self.assertEqual(price, 55_000)                 # big prior 0.55 of starting cash
        self.assertEqual(partner, e._expected_price(1, 100_000))   # the cheap one of the pair
        self.assertTrue(e._pair_plan(1, mv, 2, 80_000, 100_000)[0])   # 400 + 200, 65k <= 80k

    def test_out_of_plan_when_big_unaffordable_pair_excludes_it(self):
        e = engine(*MAP, pending=[2, 3, 4])
        mv = {1: 200.0, 2: 200.0, 3: 400.0, 4: 210.0}
        # free 40k: big (55k) does not fit; best pair = 4 + one of 1/2
        self.assertFalse(e._pair_plan(3, mv, 2, 40_000, 100_000)[0])
        self.assertTrue(e._pair_plan(4, mv, 2, 40_000, 100_000)[0])

    def test_ordinary_prior_grows_with_value(self):
        # ppo: 7 = 1450 (2 zones, the big one), 3 = 450, 1/2 = 300, 4/5/6 = 100
        e = engine({1: [1], 2: [1], 3: [2], 4: [3], 5: [3], 6: [3], 7: [2, 4]}, {1: 600, 2: 900, 3: 300, 4: 1000})
        self.assertGreater(e._expected_price(3, 100_000), e._expected_price(4, 100_000))
        self.assertLessEqual(e._expected_price(3, 100_000), 15_000)      # at most 1.5 x pp_prior_small
        self.assertEqual(e._expected_price(7, 100_000), 55_000)          # big prior unchanged

    def test_no_plan_when_nothing_fits(self):
        # 5k free, every expected price above it: no target set, so the planner must not veto (None = no opinion)
        e = engine(*MAP, pending=[2, 3, 4])
        mv = {1: 200.0, 2: 200.0, 3: 400.0, 4: 200.0}
        in_plan, price, _ = e._pair_plan(1, mv, 1, 5_000, 100_000)
        self.assertIsNone(in_plan)
        self.assertEqual(price, e._expected_price(1, 100_000))

    def test_record_price_and_memory_round_trip(self):
        e = engine(*MAP)
        e.jlog = lambda *a, **k: None
        e._record_price({"storeName": "s3", "currentHighBid": 70_000, "currentLeader": "rival"})
        e._record_price({"storeName": "s1", "currentHighBid": 0, "currentLeader": None})     # unsold: ignored
        self.assertEqual(len(e.price_hist_game), 1)
        self.assertAlmostEqual(e.price_hist_game[0][1], 0.7)
        with tempfile.TemporaryDirectory() as d:
            e.memory_path = os.path.join(d, "m.json")
            e.rival_fracs, e.late_jumps, e.clock = {}, [], SimpleNamespace(slope=0.0)
            e.save_memory()
            e2 = engine(*MAP)
            e2.jlog = lambda *a, **k: None
            e2.rival_fracs, e2.late_jumps = {}, []
            e2.load_memory(e.memory_path)
            self.assertEqual(e2.price_hist, [(e.price_hist_game[0][0], 0.7)])
            self.assertEqual(e2.price_hist_game, [])

    def test_defaults_off(self):
        self.assertFalse(BotConfig().pair_planner)


if __name__ == "__main__":
    unittest.main()
