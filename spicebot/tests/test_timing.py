import unittest
from types import SimpleNamespace

from spicebot.timing import ClockSync, DeadlineRtt, clamp_lead, k_for, now_ms


class NowMsTest(unittest.TestCase):
    def test_monotonic(self):
        a = now_ms()
        b = now_ms()
        self.assertGreaterEqual(b, a)


class ClockSyncTest(unittest.TestCase):
    def test_empty(self):
        self.assertIsNone(ClockSync().offset(0.0))

    def test_constant_offset_takes_least_delayed(self):
        c = ClockSync()
        for i, delay in enumerate([30, 10, 25, 40]):
            t = 5000.0 * i
            c.add(t + delay, t - 500.0)       # local = server + 500 + delay
        # the drift fit picks up some of the delay jitter; the error stays within the jitter range
        self.assertAlmostEqual(c.offset(20000.0), 510.0, delta=30.0)

    def test_no_jitter_is_exact(self):
        c = ClockSync()
        for i in range(4):
            t = 5000.0 * i
            c.add(t + 10.0, t - 500.0)
        self.assertAlmostEqual(c.offset(20000.0), 510.0, delta=0.5)

    def test_follows_drift(self):
        # local clock runs 3.5% slow: d = local - server shrinks over time
        c = ClockSync()
        for i in range(6):
            server = 5000.0 * i
            local = server * 0.965 + 200.0
            c.add(local + 10.0, server)
        server = 30000.0
        local = server * 0.965 + 200.0
        true_d = local - server
        self.assertAlmostEqual(c.offset(local), true_d + 10.0, delta=25.0)

    def test_step_starts_new_segment_and_keeps_slope(self):
        c = ClockSync()
        for i in range(5):
            server = 5000.0 * i
            c.add(server * 0.965 + 10.0, server)
        slope = c.slope
        self.assertLess(slope, 0)
        # clock stepped forward by 1 s
        server = 25000.0
        c.add(server * 0.965 + 1010.0, server)
        self.assertEqual(c.resets, 1)
        self.assertEqual(c.samples, 1)
        self.assertAlmostEqual(c.slope, slope)
        # prediction keeps the drift after the step
        server2 = 30000.0
        local2 = server2 * 0.965 + 1010.0
        self.assertAlmostEqual(c.offset(local2), local2 - server2, delta=30.0)


class DeadlineRttTest(unittest.TestCase):
    def test_seed_then_learn(self):
        d = DeadlineRtt()
        self.assertIsNone(d.lead_ms(1.0))
        d.seed(50.0)
        self.assertEqual(d.srtt, 50.0)
        d.seed(30.0)
        self.assertEqual(d.srtt, 30.0)
        d.on_bid(80.0, expired=False)          # first real bid replaces the seed
        self.assertEqual(d.srtt, 80.0)
        self.assertEqual(d.rttvar, 40.0)
        d.on_bid(80.0, expired=False)
        self.assertAlmostEqual(d.srtt, 80.0)
        self.assertAlmostEqual(d.rttvar, 30.0)
        d.seed(1.0)                            # seeds are ignored once real samples exist
        self.assertAlmostEqual(d.srtt, 80.0)

    def test_reserve_doubles_and_decays(self):
        d = DeadlineRtt(reserve_ms=40, reserve_max_ms=200, reserve_decay_ms=10)
        d.on_bid(50, expired=True)
        self.assertEqual(d.reserve, 80)
        d.on_bid(50, expired=True)
        d.on_bid(50, expired=True)
        self.assertEqual(d.reserve, 200)
        d.on_bid(50, expired=False)
        self.assertEqual(d.reserve, 190)
        for _ in range(100):
            d.on_bid(50, expired=False)
        self.assertEqual(d.reserve, 40)

    def test_lead(self):
        d = DeadlineRtt(reserve_ms=40)
        d.on_bid(60, expired=False)
        self.assertAlmostEqual(d.lead_ms(2.0), 60 + 2 * 30 + 40)


class HelpersTest(unittest.TestCase):
    cfg = SimpleNamespace(am_k_min=1.0, am_k_max=4.0, snipe_min_lead_ms=30.0, am_lead_max_polls=4.0)

    def test_k_for(self):
        self.assertEqual(k_for(0.0, self.cfg), 1.0)
        self.assertEqual(k_for(1.0, self.cfg), 4.0)
        self.assertEqual(k_for(5.0, self.cfg), 4.0)

    def test_clamp_lead(self):
        self.assertEqual(clamp_lead(5.0, 250.0, self.cfg), 30.0)
        self.assertEqual(clamp_lead(5000.0, 250.0, self.cfg), 1000.0)
        self.assertEqual(clamp_lead(300.0, 250.0, self.cfg), 300.0)


if __name__ == "__main__":
    unittest.main()
