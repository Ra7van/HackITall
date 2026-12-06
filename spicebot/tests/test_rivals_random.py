import random
import unittest

from tools.rivals import MODES, Rival, random_params

PRICE_KEYS = {"price", "p0", "p_slope", "p_max", "p_low", "r_hi", "p_up_every", "p_fixed", "dur"}


class RandomRival(unittest.TestCase):
    def test_same_seed_same_bot(self):
        self.assertEqual(random_params(random.Random(7)), random_params(random.Random(7)))

    def test_params_stay_in_sane_bounds(self):
        for seed in range(300):
            auction_base, price_base, p = random_params(random.Random(seed))
            self.assertIn(auction_base, MODES)
            self.assertIn(price_base, MODES)
            self.assertLessEqual(p["cap_frac"], 0.95)
            self.assertGreater(p["cap_frac"], 0.0)
            for k in ("p0", "p_max", "p_low", "p_fixed"):
                if k in p:
                    self.assertTrue(0.3 <= p[k] <= 0.7, (seed, k, p[k]))
            self.assertGreaterEqual(p["dur"], 10)

    def test_rival_builds_with_a_full_style(self):
        r = Rival(None, "random", {"seed": 3})
        self.assertIn(r.P["auction"], {m["auction"] for m in MODES.values()})
        self.assertIn(r.P["price"], {m["price"] for m in MODES.values()})
        style = next(m for m in MODES.values() if m["price"] == r.P["price"])
        for k in PRICE_KEYS & set(style):
            self.assertIn(k, r.P)


if __name__ == "__main__":
    unittest.main()
