import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine, RoundPlan
from spicebot.config import BotConfig


def make(**cfg):
    w = SimpleNamespace(auction_settings={"bidCooldownMs": 500, "pollIntervalMs": 250, "minBid": 1},
                        team_name="us", open_rounds={}, closed_rounds={}, store_by_name={})
    eng = AuctionEngine(w, None, BotConfig(amount_v2=True, **cfg), None, lambda *a, **k: None)
    eng.clock.add(1_000_000.0, 1_000_000.0)       # local == server
    return eng


class SnipeAmountTest(unittest.TestCase):
    def plan(self, cap=50_000, m=0.3, floor=0, amount=1):
        return RoundPlan(round_id=1, store_id=1, ends_at=0.0, cap=cap, amount=amount, v2=True, m=m, floor=floor)

    def test_markup_over_visible_high(self):
        eng = make()
        self.assertEqual(eng.snipe_amount(self.plan(), 4042), 5255)          # ceil(4042 * 1.3)

    def test_small_high_still_beats_by_increment(self):
        eng = make()
        self.assertEqual(eng.snipe_amount(self.plan(m=0.0), 3), 4)

    def test_capped_when_markup_exceeds_cap(self):
        eng = make()
        self.assertEqual(eng.snipe_amount(self.plan(cap=10_000), 9_000), 10_000)

    def test_over_cap_when_high_already_above(self):
        eng = make()
        self.assertGreater(eng.snipe_amount(self.plan(cap=10_000), 10_000), 10_000)   # caller skips

    def test_empty_round_min_bid_or_floor(self):
        eng = make()
        self.assertEqual(eng.snipe_amount(self.plan(), 0), 1)
        self.assertEqual(eng.snipe_amount(self.plan(floor=6000), 0), 6000)

    def test_retry_after_too_low_uses_planned_amount(self):
        eng = make()
        self.assertEqual(eng.snipe_amount(self.plan(amount=50_000), 20_000), 50_000)


class MarginLearningTest(unittest.TestCase):
    def test_prior_then_quantile_and_clamps(self):
        eng = make()
        self.assertAlmostEqual(eng.amount_margin(), eng.cfg.amount_m_prior)
        eng.late_jumps = [0.0] * 9 + [0.5]
        self.assertAlmostEqual(eng.amount_margin(), eng.cfg.amount_m_min)    # q90 = 0 -> min markup
        eng.late_jumps = [0.0] * 5 + [0.4] * 5
        self.assertAlmostEqual(eng.amount_margin(), 0.4)
        eng.late_jumps = [5.0] * 10
        self.assertAlmostEqual(eng.amount_margin(), eng.cfg.amount_m_max)

    def test_record_jump_uses_high_visible_before_window(self):
        eng = make()
        ends = 1_010_000.0
        eng.round_hist[7] = [(1_002_000.0, 1000, "a"), (ends - 1000.0, 2000, "b"), (ends - 100.0, 5000, "c")]
        eng._record_jump(7, {"currentHighBid": 5000, "currentLeader": "c", "endsAtEpochMs": ends})
        self.assertEqual(len(eng.late_jumps), 1)
        self.assertAlmostEqual(eng.late_jumps[0], 1.5)          # 5000 / 2000 - 1 (the 5000 came too late)
        self.assertNotIn(7, eng.round_hist)

    def test_record_jump_skips_our_wins_and_empty_rounds(self):
        eng = make()
        eng.round_hist[1] = [(1_000_100.0, 100, "a")]
        eng._record_jump(1, {"currentHighBid": 900, "currentLeader": "us", "endsAtEpochMs": 1_010_000.0})
        eng._record_jump(2, {"currentHighBid": 0, "currentLeader": None, "endsAtEpochMs": 1_010_000.0})
        eng.round_hist[3] = [(1_009_950.0, 800, "a")]          # only a late bid: nothing was visible
        eng._record_jump(3, {"currentHighBid": 800, "currentLeader": "a", "endsAtEpochMs": 1_010_000.0})
        self.assertEqual(eng.late_jumps, [])

    def test_memory_round_trip(self):
        import os
        import tempfile
        eng = make(clock_drift_v3=True)
        eng.late_jumps = [0.1, 0.2]
        eng.clock.slope = -0.05
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.json")
            eng.memory_path = path
            eng.save_memory()
            eng2 = make(clock_drift_v3=True)
            eng2.clock = type(eng.clock)(drift_aware=True)
            eng2.load_memory(path)
            self.assertEqual(eng2.late_jumps, [0.1, 0.2])
            self.assertAlmostEqual(eng2.clock.slope, -0.05)
            self.assertTrue(eng2.clock.learned)


if __name__ == "__main__":
    unittest.main()
