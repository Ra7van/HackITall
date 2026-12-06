import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine
from spicebot.config import BotConfig


def engine(stores, zones, pending=(), big_prices=(), **cfg):
    """stores: {sid: [zone ids]}, zones: {zid: pop}."""
    e = AuctionEngine.__new__(AuctionEngine)
    e.cfg = BotConfig(big_store_budget=True, keep_big_slot=True, value_ppo=True, **cfg)
    members = {z: [s for s, zs in stores.items() if z in zs] for z in zones}
    e.w = SimpleNamespace(stores={s: SimpleNamespace(zones=list(zs), shelf=10_000, owner=None) for s, zs in stores.items()},
                          zones={z: SimpleNamespace(pop=p, store_ids=members[z]) for z, p in zones.items()},
                          c_min=10, balance=100_000, auction_settings={"startingBalance": 100_000, "minBid": 1})
    e.est = SimpleNamespace(reservation=100.0, dpc=1.0)
    e.big_prices = list(big_prices)
    e._consensus_score = lambda sid: 0.5
    e._pending_store_ids = lambda sid: set(pending) - {sid}
    return e


# 1, 2: ordinary (zone 1); 3: 2-zone; 4: ordinary (zone 2)
MAP = ({1: [1], 2: [1], 3: [1, 2], 4: [2]}, {1: 600, 2: 400})


class KeepBigSlot(unittest.TestCase):
    def test_skips_second_ordinary_while_big_affordable_ahead(self):
        e = engine(*MAP, pending=[3, 4])
        self.assertTrue(e._keep_slot_skip(2, [1], 1, False, 80_000, 100_000))   # 55k <= 0.85 * 80k

    def test_bids_on_big(self):
        e = engine(*MAP, pending=[3, 4])
        self.assertFalse(e._keep_slot_skip(3, [1], 1, False, 80_000, 100_000))

    def test_releases_when_no_big_left(self):
        e = engine(*MAP, pending=[4])
        self.assertFalse(e._keep_slot_skip(2, [1], 1, False, 80_000, 100_000))

    def test_releases_when_big_out_of_reach(self):
        e = engine(*MAP, pending=[3, 4])
        self.assertFalse(e._keep_slot_skip(2, [1], 1, False, 20_000, 100_000))  # 55k > 0.85 * 20k

    def test_must_wins(self):
        e = engine(*MAP, pending=[3, 4])
        self.assertFalse(e._keep_slot_skip(2, [1], 1, True, 80_000, 100_000))

    def test_first_slot_is_free(self):
        e = engine(*MAP, pending=[3, 4])
        self.assertFalse(e._keep_slot_skip(1, [], 2, False, 100_000, 100_000))

    def test_no_holding_once_we_own_a_big(self):
        e = engine(*MAP, pending=[1, 2])
        self.assertFalse(e._keep_slot_skip(4, [3], 1, False, 80_000, 100_000))

    def test_flag_off_never_skips(self):
        e = engine(*MAP, pending=[3, 4])
        e.cfg.keep_big_slot = False
        self.assertFalse(e._keep_slot_skip(2, [1], 1, False, 80_000, 100_000))

    def test_big_means_two_zones_not_crowd_score(self):
        e = engine(*MAP)
        e._consensus_score = lambda sid: 0.95
        self.assertTrue(e.is_big(3))
        self.assertFalse(e.is_big(1))           # crowd score no longer makes a 1-zone outpost big

    def test_big_falls_back_to_ppo_top_without_multizone(self):
        # 10 single-zone outposts, zone sizes differ: top 20% by ppo (2 outposts) count as big
        stores = {i: [i] for i in range(1, 11)}
        zones = {i: 100 * i for i in range(1, 11)}
        e = engine(stores, zones)
        self.assertTrue(e.is_big(10) and e.is_big(9))
        self.assertFalse(e.is_big(8) or e.is_big(1))

    def test_weak_two_zone_outpost_is_not_big(self):
        # outposts 1..9 alone in zones of 1000..1800 people; outpost 10 spans two crowded zones (500/5 each = 200)
        stores = {i: [i] for i in range(1, 10)}
        stores.update({10: [10, 11], **{i: [10] for i in range(11, 15)}, **{i: [11] for i in range(15, 19)}})
        zones = {i: 1000 + 100 * (i - 1) for i in range(1, 10)}
        zones.update({10: 500, 11: 500})
        e = engine(stores, zones)
        self.assertFalse(e.is_big(10))                       # 2 zones but below the map median
        self.assertTrue(e.is_big(9) and e.is_big(6))         # fallback: top 20% by ppo
        self.assertFalse(e.is_big(5))

    def test_big_price_memory_kept_apart_per_definition(self):
        import os
        import tempfile
        mk = lambda **c: AuctionEngine(SimpleNamespace(auction_settings={}, team_name="us"), None, BotConfig(**c),  # noqa: E731
                                       None, lambda *a, **k: None)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.json")
            old = mk(big_store_budget=True)
            old.big_prices, old.memory_path = [0.3, 0.3], path
            old.save_memory()
            new = mk(big_store_budget=True, keep_big_slot=True)
            new.load_memory(path)
            self.assertEqual(new.big_prices, [])            # old definition (crowd score) not mixed in
            new.big_prices = [0.7, 0.7]
            new.save_memory()
            again = mk(big_store_budget=True)
            again.load_memory(path)
            self.assertEqual(again.big_prices, [0.3, 0.3])  # and the old list survives

    def test_defaults_off(self):
        self.assertFalse(BotConfig().keep_big_slot)


if __name__ == "__main__":
    unittest.main()
