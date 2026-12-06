import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine
from spicebot.config import BotConfig


def engine(stores, zones, shelf=None, **cfg):
    """stores: {sid: [zone ids]}, zones: {zid: pop}; zone membership derived from stores."""
    e = AuctionEngine.__new__(AuctionEngine)
    e.cfg = BotConfig(**cfg)
    members = {z: [s for s, zs in stores.items() if z in zs] for z in zones}
    st = {s: SimpleNamespace(id=s, zones=list(zs), shelf=(shelf or {}).get(s, 10_000), owner=None)
          for s, zs in stores.items()}
    e.w = SimpleNamespace(stores=st, zones={z: SimpleNamespace(pop=p, store_ids=members[z]) for z, p in zones.items()},
                          team_name="us", closed_rounds={}, store_by_name={}, c_min=10, balance=100_000,
                          auction_settings={"startingBalance": 100_000, "maxStoresPerTeam": 2},
                          membership_coverage=lambda: 1.0, stores_of=lambda t: [])
    e.est = SimpleNamespace(reservation=69.0, dpc=1.5)
    e.balances, e.participants = {}, []
    return e


STORES = {1: [1], 2: [1], 3: [1, 2], 4: [2], 9: []}
ZONES = {1: 600, 2: 400}


class PopulationPerOutpost(unittest.TestCase):
    def test_ppo_sums_population_per_outpost(self):
        e = engine(STORES, ZONES)
        self.assertEqual(e.ppo(1), 200.0)
        self.assertEqual(e.ppo(3), 400.0)          # 600/3 + 400/2: the 2-zone outpost
        self.assertEqual(e.ppo(4), 200.0)

    def test_ppo_zero_without_zones(self):
        e = engine(STORES, ZONES)
        self.assertEqual(e.ppo(9), 0.0)
        e.w.stores[9].zones = [77]                  # zone missing from the map (older API)
        self.assertEqual(e.ppo(9), 0.0)

    def test_marginal_values_use_ppo_when_flag_on(self):
        mv = engine(STORES, ZONES, value_ppo=True).marginal_values(None)
        self.assertEqual(max(mv, key=mv.get), 3)
        self.assertAlmostEqual(mv[1], 200.0)
        self.assertAlmostEqual(mv[9], 0.0)

    def test_shelf_caps_ppo(self):
        # shelf 30 units, dpc 1.5, buy share (69-10)/(2*69): cap = 30 / (1.5 * 0.4275) ~ 46.8 customers
        e = engine(STORES, ZONES, shelf={3: 30}, value_ppo=True)
        self.assertLess(e._ppo_capped(3), 50.0)
        self.assertEqual(e._ppo_capped(1), 200.0)

    def test_defaults_off(self):
        c = BotConfig()
        self.assertFalse(c.value_ppo)
        self.assertEqual(c.big_ppo_top, 0.2)


if __name__ == "__main__":
    unittest.main()
