import unittest

from tools.campaign import VARIANTS, fillers, parse_variants


class CampaignArgs(unittest.TestCase):
    def test_default_variants(self):
        self.assertEqual(parse_variants(None), VARIANTS)

    def test_parse_two_variants(self):
        self.assertEqual(parse_variants(["A=configs/strat_a.json", "B=configs/strat_b.json"]),
                         {"A": "configs/strat_a.json", "B": "configs/strat_b.json"})

    def test_bad_variant_rejected(self):
        with self.assertRaises(SystemExit):
            parse_variants(["nonsense"])

    def test_duplicate_variant_name_rejected(self):
        with self.assertRaises(SystemExit):
            parse_variants(["A=configs/strat_a.json", "A=configs/strat_b.json"])

    def test_custom_fillers_cycle(self):
        self.assertEqual(fillers(3, ["rival-random", "rival-sniper"]), ["rival-random", "rival-sniper", "rival-random"])

    def test_fillers_cycle_to_fill_twenty_teams(self):
        f = fillers(18)
        self.assertEqual(len(f), 18)
        self.assertEqual(fillers(14), fillers(18)[:14])     # 6 variants: same rivals as before


if __name__ == "__main__":
    unittest.main()
