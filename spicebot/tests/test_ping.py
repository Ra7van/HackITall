import unittest

from tools.ping import summarize


class PingTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(summarize([], 3), {"n": 0, "failures": 3})

    def test_constant(self):
        s = summarize([50.0] * 20)
        self.assertEqual(s["n"], 20)
        self.assertEqual(s["p50"], 50.0)
        self.assertEqual(s["srtt"], 50.0)
        self.assertLess(s["rttvar"], 1.0)
        self.assertGreater(s["lead_ms"], 50.0)

    def test_ignores_bad_samples(self):
        s = summarize([None, 0, 40.0, 60.0])
        self.assertEqual(s["n"], 2)
        self.assertEqual(s["min"], 40.0)
        self.assertEqual(s["max"], 60.0)


if __name__ == "__main__":
    unittest.main()
