import unittest
from types import SimpleNamespace

from spicebot.config import BotConfig
from spicebot.pricing import PricingEngine


class _World:
    def __init__(self, ratings, owners):
        self.tick = 50
        self.stores = {sid: SimpleNamespace(zones=[1], rating=r, owner=owners[sid]) for sid, r in ratings.items()}

    def my_store_ids(self):
        return [sid for sid, s in self.stores.items() if s.owner == "us"]

    def zone_owned_members(self, z):
        return [sid for sid, s in self.stores.items() if s.owner]


class _Est:
    reservation = 200.0
    zone_avg = {1: 100.0}

    def __init__(self, slope=1.0):
        self.slope = slope

    def willing_for(self, sid, price, tick, ratings=None):
        return max(0, int((200 - price) * self.slope))


def engine(ratings, owners, est=None, **cfg):
    c = BotConfig(rating_floor=True, **cfg)
    return PricingEngine(_World(ratings, owners), est or _Est(), c, SimpleNamespace(rmax=5.0), None,
                         lambda *a, **k: None)


class RatingFloorTest(unittest.TestCase):
    owners = {1: "us", 2: "them", 3: None}

    def test_below_target_caps_price(self):
        e = engine({1: 4.0, 2: 4.5, 3: 4.9}, self.owners)
        p, why = e.rating_floor_price(1, 130, avail=10**6, u=50, remaining=300, end=500,
                                      ratings={1: 4.0, 2: 4.5, 3: 4.9})
        self.assertEqual(p, 92)                         # zone average 100 - 8%
        self.assertAlmostEqual(why["target"], 4.65)     # unowned store 3 is ignored

    def test_above_target_no_change(self):
        e = engine({1: 4.7, 2: 4.5, 3: None}, self.owners)
        p, why = e.rating_floor_price(1, 130, 10**6, 50, 300, 500, {1: 4.7, 2: 4.5})
        self.assertEqual((p, why), (130, {}))

    def test_target_capped_at_rmax(self):
        e = engine({1: 4.95, 2: 4.95, 3: None}, self.owners)
        p, why = e.rating_floor_price(1, 130, 10**6, 50, 300, 500, {1: 4.95, 2: 4.95})
        self.assertEqual(why["target"], 5.0)
        self.assertEqual(p, 92)

    def test_never_below_cost(self):
        e = engine({1: 4.0, 2: 4.5, 3: None}, self.owners)
        p, _ = e.rating_floor_price(1, 130, 10**6, 90, 300, 500, {1: 4.0, 2: 4.5})
        self.assertEqual(p, int(90 * e.cfg.price_floor_markup))

    def test_stock_limits_undercut(self):
        e = engine({1: 4.0, 2: 4.5, 3: None}, self.owners)
        # at 92 the demand is 108 units; with 90 in stock the lowest price that fits is 110
        p, _ = e.rating_floor_price(1, 130, 90, 50, 300, 500, {1: 4.0, 2: 4.5})
        self.assertEqual(p, 110)

    def test_no_rivals_or_late_game(self):
        e = engine({1: 4.0, 2: 4.5, 3: None}, {1: "us", 2: "us", 3: None})
        self.assertEqual(e.rating_floor_price(1, 130, 10**6, 50, 300, 500, {1: 4.0, 2: 4.5})[0], 130)
        e = engine({1: 4.0, 2: 4.5, 3: None}, self.owners)
        self.assertEqual(e.rating_floor_price(1, 130, 10**6, 50, 40, 500, {1: 4.0, 2: 4.5})[0], 130)

    def test_never_raises_price(self):
        e = engine({1: 4.0, 2: 4.5, 3: None}, self.owners)
        self.assertEqual(e.rating_floor_price(1, 80, 10**6, 50, 300, 500, {1: 4.0, 2: 4.5})[0], 80)


if __name__ == "__main__":
    unittest.main()
