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

    def __init__(self, avg=100.0, slope=1.0):
        self.zone_avg = {1: avg} if avg else {}
        self.slope = slope

    def willing_for(self, sid, price, tick, ratings=None):
        return max(0, int((200 - price) * self.slope))


def engine(ratings, owners, est=None, **cfg):
    c = BotConfig(rating_contest=True, **cfg)
    return PricingEngine(_World(ratings, owners), est or _Est(), c, SimpleNamespace(rmax=5.0), None,
                         lambda *a, **k: None)


BIG = 10 ** 6


class ContestTest(unittest.TestCase):
    def test_monopoly_untouched(self):
        e = engine({1: 3.0, 2: 3.0}, {1: "us", 2: None})
        self.assertEqual(e.contest_price(1, 130, BIG, 50, 10, 500, {1: 3.0}), (130, {}))

    def test_early_undercut_in_crowded_zone(self):
        r = {1: 3.5, 2: 3.4, 3: 3.4}
        e = engine(r, {1: "us", 2: "a", 3: "b"})
        p, why = e.contest_price(1, 110, BIG, 50, 10, 500, r)
        self.assertEqual(p, 97)                       # zone average 100 - 3%
        self.assertEqual(why["rule"], "early")

    def test_no_early_undercut_with_one_rival_or_late(self):
        r = {1: 3.5, 2: 3.4}
        e = engine(r, {1: "us", 2: "a"})
        self.assertEqual(e.contest_price(1, 110, BIG, 50, 10, 500, r)[0], 110)
        r3 = {1: 3.5, 2: 3.4, 3: 3.4}
        e3 = engine(r3, {1: "us", 2: "a", 3: "b"})
        self.assertEqual(e3.contest_price(1, 110, BIG, 50, 300, 500, r3)[0], 110)   # past 40% of the game

    def test_behind_never_above_average(self):
        r = {1: 4.4, 2: 5.0}
        e = engine(r, {1: "us", 2: "a"})
        p, why = e.contest_price(1, 112, BIG, 50, 450, 500, r)
        self.assertEqual((p, why["rule"]), (100, "behind"))

    def test_ahead_late_no_change(self):
        r = {1: 5.0, 2: 4.6, 3: 4.0}
        e = engine(r, {1: "us", 2: "a", 3: "b"})
        self.assertEqual(e.contest_price(1, 112, BIG, 50, 300, 500, r), (112, {}))

    def test_never_below_cost_markup(self):
        r = {1: 3.5, 2: 3.4, 3: 3.4}
        e = engine(r, {1: "us", 2: "a", 3: "b"})
        p, _ = e.contest_price(1, 110, BIG, 95, 10, 500, r)
        self.assertEqual(p, int(95 * e.cfg.price_floor_markup))

    def test_no_stockout_from_undercut(self):
        r = {1: 3.5, 2: 3.4, 3: 3.4}
        e = engine(r, {1: "us", 2: "a", 3: "b"})
        # at 97 we would sell 103 units but only 100 are available: the price stays where stock suffices
        p, _ = e.contest_price(1, 110, 100, 50, 10, 500, r)
        self.assertEqual(p, 100)

    def test_no_zone_average_yet(self):
        r = {1: 3.5, 2: 3.4, 3: 3.4}
        e = engine(r, {1: "us", 2: "a", 3: "b"}, est=_Est(avg=None))
        self.assertEqual(e.contest_price(1, 110, BIG, 50, 10, 500, r), (110, {}))

    def test_never_raises_price(self):
        r = {1: 4.0, 2: 5.0}
        e = engine(r, {1: "us", 2: "a"})
        self.assertEqual(e.contest_price(1, 90, BIG, 50, 10, 500, r)[0], 90)


if __name__ == "__main__":
    unittest.main()
