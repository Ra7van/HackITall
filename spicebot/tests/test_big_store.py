import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine
from spicebot.config import BotConfig


def engine(stores, scores, pending=(), big_prices=(), **cfg):
    e = AuctionEngine.__new__(AuctionEngine)
    e.cfg = BotConfig(reserve_v2=True, big_store_budget=True, **cfg)
    e.w = SimpleNamespace(stores={k: SimpleNamespace(zones=z) for k, z in stores.items()},
                          zones={1: SimpleNamespace(pop=1000)}, c_min=10, balance=100_000,
                          auction_settings={"startingBalance": 100_000, "minBid": 1})
    e.est = SimpleNamespace(reservation=100.0, dpc=1.0)
    e.big_prices = list(big_prices)
    e._consensus_score = lambda sid: scores[sid]
    e._pending_store_ids = lambda sid: set(pending)
    return e


class BigStore(unittest.TestCase):
    def test_two_zone_store_is_big_even_if_crowd_ranks_it_low(self):
        e = engine({1: [1, 2], 2: [3], 3: [4]}, {1: 0.1, 2: 0.95, 3: 0.2})
        self.assertTrue(e.is_big(1))           # 2 zones
        self.assertTrue(e.is_big(2))           # top by crowd score
        self.assertFalse(e.is_big(3))

    def test_defaults_match_spec(self):
        c = BotConfig()
        self.assertEqual((c.amount_m_prior, c.reserve_max_frac_v2, c.big_share), (0.25, 0.20, 0.85))
        self.assertEqual(c.reserve_boot_ticks_v2, 6)
        self.assertFalse(c.reserve_v2 or c.big_store_budget or c.amount_v2 or c.rating_contest)

    def test_reserve_v2_capped_at_fifth_of_cash(self):
        e = engine({1: [1], 2: [1]}, {1: 0.5, 2: 0.5})
        self.assertLessEqual(e.reserve_needed(2), 20_000)
        e.cfg.reserve_v2 = False
        self.assertGreaterEqual(e.reserve_needed(2), engine({1: [1], 2: [1]}, {1: .5, 2: .5}).reserve_needed(2))

    def test_big_store_takes_85_percent_of_free_cash(self):
        e = engine({1: [1, 2]}, {1: 0.3})
        cap, why = e._big_store_cap(1, [], 2, 80_000, 100_000, 20_000)
        self.assertEqual((cap, why), (68_000, "big"))

    def test_cheap_store_keeps_money_for_pending_big_one(self):
        e = engine({1: [1], 2: [2, 3]}, {1: 0.3, 2: 0.3}, pending=[2], big_prices=[0.3, 0.3])
        cap, why = e._big_store_cap(1, [], 2, 80_000, 100_000, 60_000)
        self.assertEqual((cap, why), (50_000, "keep"))         # 80k free - 30k expected big price

    def test_no_holding_back_once_we_own_a_store_or_big_unaffordable(self):
        e = engine({1: [1], 2: [2, 3], 3: [4]}, {1: 0.3, 2: 0.3, 3: 0.3}, pending=[2])
        self.assertIsNone(e._big_store_cap(1, [3], 1, 80_000, 100_000, 60_000))     # need 1: never starve
        e.big_prices = [0.9, 0.9]
        self.assertIsNone(e._big_store_cap(1, [], 2, 80_000, 100_000, 60_000))      # big store out of reach
        e.big_prices = []
        self.assertIsNone(engine({1: [1]}, {1: 0.3})._big_store_cap(1, [], 2, 80_000, 100_000, 60_000))  # none left


if __name__ == "__main__":
    unittest.main()
