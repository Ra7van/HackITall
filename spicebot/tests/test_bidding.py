import unittest

from spicebot import bidding as b
from spicebot.config import BotConfig


class BiddingTest(unittest.TestCase):
    def setUp(self):
        self.cfg = BotConfig()

    def test_progress_share_grows(self):
        s0 = b.progress_share(0.0, 2, self.cfg)
        s1 = b.progress_share(1.0, 2, self.cfg)
        self.assertAlmostEqual(s0, self.cfg.ab_share_start_first)
        self.assertAlmostEqual(s1, 1.0)
        self.assertAlmostEqual(b.progress_share(0.0, 1, self.cfg), self.cfg.ab_share_start_last)

    def test_quality_mult_range(self):
        self.assertAlmostEqual(b.quality_mult(0.0, self.cfg), self.cfg.ab_quality_min)
        self.assertAlmostEqual(b.quality_mult(2.0, self.cfg), self.cfg.ab_quality_max)

    def test_desperation(self):
        self.assertEqual(b.desperation(2, 2, 0.5, 0, self.cfg), 0.0)
        self.assertAlmostEqual(b.desperation(0, 2, 0.5, 0, self.cfg), self.cfg.ab_desp_deficit)
        self.assertEqual(b.desperation(0, 2, 1.0, 10, self.cfg), 1.0)
        self.assertAlmostEqual(b.desperation(1, 2, 0.0, 2, self.cfg), 2 * self.cfg.ab_desp_loss)

    def test_adaptive_share_clipped(self):
        self.assertLessEqual(b.adaptive_share(1.0, 2, 1.0, 1.0, self.cfg), 1.0)
        self.assertGreaterEqual(b.adaptive_share(0.0, 2, 0.0, 0.0, self.cfg), 0.0)

    def test_skip_threshold(self):
        self.assertEqual(b.skip_threshold(0.6, 0.0), 0.6)
        self.assertEqual(b.skip_threshold(0.6, 1.0), 0.0)

    def test_bid_amount(self):
        self.assertEqual(b.bid_amount(100, 500, 0.0, 1, 10), 101)
        self.assertEqual(b.bid_amount(100, 500, 1.0, 1, 10), 500)
        self.assertEqual(b.bid_amount(100, 50, 0.0, 1, 10), 50)     # never above the cap
        self.assertEqual(b.bid_amount(0, 500, 0.0, 1, 10), 10)      # never below the minimum bid

    def test_top_store_cap(self):
        cfg = self.cfg
        self.assertEqual(b.top_store_cap(cfg.ab_top_quality - 0.01, 10000, 10000, 0, 2, cfg), 0)
        top = b.top_store_cap(1.0, 10000, 10000, 0, 2, cfg)
        keep = int(cfg.reserve_min_frac * 10000 * 2)
        self.assertEqual(top, min(int(cfg.ab_top_share * 10000), 10000 - keep))
        self.assertEqual(b.top_store_cap(1.0, 100, 10000, 1, 1, cfg), 0)   # not enough left


if __name__ == "__main__":
    unittest.main()
