import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine
from spicebot.config import BotConfig


class _World:
    def __init__(self, me, stores):
        self.team_name = me
        self.stores = {sid: SimpleNamespace(zones=z, owner=o) for sid, (z, o) in stores.items()}
        self.auction_settings = {"maxStoresPerTeam": 2}
        self.closed_rounds = {}
        self.open_rounds = {}

    def stores_of(self, team):
        return [sid for sid, s in self.stores.items() if s.owner == team]


def make(me, stores, friends, balances):
    eng = AuctionEngine(_World(me, stores), None, BotConfig(friendly_teams=friends), None, lambda *a, **k: None)
    eng.balances = balances
    return eng


class FriendlyTest(unittest.TestCase):
    stores = {1: ([1], None), 2: ([2], None), 3: ([1, 3], None), 4: ([4], "B")}

    def test_off_by_default(self):
        eng = AuctionEngine(_World("A", self.stores), None, BotConfig(), None, lambda *a, **k: None)
        self.assertIsNone(eng._friendly_skip(10, 1))

    def test_split_rounds(self):
        bal = {"A": 1, "B": 1, "C": 1}
        a = make("A", {1: ([1], None)}, ["B"], bal)
        b = make("B", {1: ([1], None)}, ["A"], bal)
        res_a = [a._friendly_skip(r, 1) for r in range(10, 14)]
        res_b = [b._friendly_skip(r, 1) for r in range(10, 14)]
        for x, y in zip(res_a, res_b):
            self.assertTrue((x is None) != (y is None))       # exactly one of the two bids each round

    def test_avoid_friend_zone(self):
        eng = make("A", {1: ([1], None), 5: ([1], "B")}, ["B"], {"A": 1, "B": 1})
        self.assertEqual(eng._friendly_skip(10, 1), "friend_zone")

    def test_friend_with_full_slots_does_not_split(self):
        st = {1: ([1], None), 5: ([7], "B"), 6: ([8], "B")}
        eng = make("A", st, ["B"], {"A": 1, "B": 1})
        self.assertIsNone(eng._friendly_skip(11, 1))
        self.assertIsNone(eng._friendly_skip(10, 1))

    def test_never_when_empty_late(self):
        eng = make("A", {i: ([i], None) for i in range(1, 11)}, ["B"], {"A": 1, "B": 1})
        eng.w.closed_rounds = {i: {} for i in range(6)}          # 60% of the auction gone, we hold nothing
        self.assertIsNone(eng._friendly_skip(11, 1))


if __name__ == "__main__":
    unittest.main()
