"""Clock drift as seen on the practice server (game 15, 5 Dec 2026): the server clock runs ~5% fast and is
stepped back ~1.5 s every ~30 s. Our local clock is the true time here."""
import unittest

from spicebot.timing import ClockSync, _parse_skew, skewed

RATE = 0.05          # server runs 5% fast
PERIOD = 30000.0     # ... and is stepped back every 30 s of real time
STEP = RATE * PERIOD  # by exactly what it gained, so the long-run rates agree
DELAY = 12.0         # one-way delay of an event / a bid
ROUND = 10000.0      # round length in server ms
GAP = 250.0          # server-side pause between rounds (poll interval)
LEAD = 60.0          # how long before the deadline our bid leaves


def server_at(t: float, phase: float = 0.0) -> float:
    """Server clock at real (local) time t."""
    return t * (1 + RATE) - STEP * int((t + phase) // PERIOD)


def first_real_time(server_ms: float, phase: float, t0: float) -> float:
    """First real time >= t0 at which the server clock reaches server_ms."""
    t = t0
    while server_at(t, phase) < server_ms:
        t += 1.0
    return t


def run_auction(drift_aware: bool, rounds: int = 27, phase: float = 7000.0):
    """Replay a sequential auction; return per round (arrival_vs_deadline_ms, woke_after_close)."""
    c = ClockSync(drift_aware=drift_aware)
    out = []
    t = 1000.0
    for _ in range(rounds):
        start = server_at(t, phase)
        recv = t + DELAY
        c.add(recv, start)
        ends = start + ROUND
        target = ends - LEAD
        fire = target + c.offset(recv)
        for _ in range(6):                      # the snipe re-reads the offset while it sleeps
            fire = target + c.offset(fire) - (c.uncertainty(fire) if drift_aware else 0.0)
        close_real = first_real_time(ends, phase, t)          # server sees now >= endsAt
        close_seen = first_real_time(ends + GAP, phase, t) + DELAY   # CLOSED reaches us after the next poll
        arrival = fire + DELAY
        out.append((server_at(arrival, phase) - ends, fire > close_seen, arrival < close_real))
        t = first_real_time(ends + GAP, phase, t)            # next round opens on the next poll
    return out


class SawtoothTest(unittest.TestCase):
    def test_v2_misses_rounds(self):
        res = run_auction(drift_aware=False)
        missed = sum(1 for _, woke_late, _ in res if woke_late)
        self.assertGreater(missed, len(res) // 3)   # the bug: about 2 of every 3 rounds

    def test_v3_bids_every_round_in_time(self):
        for phase in (0.0, 3000.0, 7000.0, 12000.0, 21000.0, 29000.0):   # where the step falls in a round
            res = run_auction(drift_aware=True, phase=phase)
            for i, (vs_deadline, woke_late, in_time) in enumerate(res):
                self.assertFalse(woke_late, f"phase {phase}: round {i} woke after close")
                self.assertTrue(in_time, f"phase {phase}: round {i} bid late by {vs_deadline:.0f} ms")
            # rounds without a clock step inside them land close to the deadline (within ~4 leads)
            close_ones = [v for v, _, _ in res[2:] if v > -4 * LEAD - 100]
            self.assertGreaterEqual(len(close_ones), (len(res) - 2) // 2, f"phase {phase}")

    def test_v3_without_drift_is_exact(self):
        c = ClockSync(drift_aware=True)
        for i in range(8):
            t = 10250.0 * i
            c.add(t + DELAY, t - 3000.0)
        self.assertAlmostEqual(c.offset(90000.0), 3000.0 + DELAY, delta=1.0)
        self.assertEqual(c.resets, 0)

    def test_v3_learns_the_rate(self):
        c = ClockSync(drift_aware=True)
        for i in range(6):
            t = 1000.0 + 10250.0 * i
            c.add(t + DELAY, server_at(t))
        self.assertAlmostEqual(c.slope, -RATE, delta=0.006)     # d = local - server = -RATE * t

    def test_step_back_restarts_but_keeps_slope(self):
        c = ClockSync(drift_aware=True)
        for i in range(3):
            t = 1000.0 + 9000.0 * i
            c.add(t, t * (1 + RATE))
        slope = c.slope
        resets = c.resets
        t = 28000.0
        c.add(t, t * (1 + RATE) - 1500.0)          # server stepped back
        self.assertEqual(c.resets, resets + 1)
        self.assertAlmostEqual(c.slope, slope, delta=1e-9)
        # prediction 5 s later follows the carried drift from the new sample
        self.assertAlmostEqual(c.offset(t + 5000.0), 1500.0 - RATE * t + slope * 5000.0, delta=5.0)

    def test_huge_forward_step_restarts(self):
        c = ClockSync(drift_aware=True)
        c.add(0.0, 0.0)
        c.add(10000.0, 10000.0)
        c.add(20000.0, 20000.0 + 5000.0)           # server jumped 5 s forward: not a clock rate
        self.assertEqual(c.resets, 1)
        self.assertAlmostEqual(c.offset(20000.0), -5000.0, delta=1.0)

    def test_v2_unchanged_by_default(self):
        c = ClockSync()
        self.assertFalse(c.drift_aware)
        c.add(0.0, 0.0)
        c.add(10000.0, 10000.0 * (1 + RATE))       # -500 ms: v2 treats it as a jump
        self.assertEqual(c.resets, 1)

    def test_uncertainty(self):
        c = ClockSync(drift_aware=True)
        self.assertEqual(c.uncertainty(5.0), 0.0)
        c.add(0.0, 0.0)
        self.assertAlmostEqual(c.uncertainty(10000.0), 1000.0)    # unknown drift: worst plausible rate
        c.add(10000.0, 10000.0 * (1 + RATE))
        self.assertTrue(c.learned)
        self.assertAlmostEqual(c.uncertainty(20000.0), 50.0)      # known drift: small residual

    def test_seed_slope(self):
        c = ClockSync(drift_aware=True)
        c.seed_slope(-0.048)
        c.add(0.0, 0.0)
        self.assertAlmostEqual(c.offset(10000.0), -480.0, delta=1.0)
        c.seed_slope(5.0)                           # implausible values and seeding mid-segment are ignored
        self.assertAlmostEqual(c.slope, -0.048)


class SkewHookTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(_parse_skew("-0.05,30000,1500"), (-0.05, 30000.0, 1500.0))
        self.assertIsNone(_parse_skew(""))
        self.assertIsNone(_parse_skew("x"))
        self.assertIsNone(_parse_skew("0.9,1,1"))
        self.assertIsNone(_parse_skew("0.1,0,1"))

    def test_skewed_matches_server_sawtooth(self):
        sk = (-0.05, 30000.0, 1500.0)
        self.assertEqual(skewed(1234.0, None), 1234.0)
        self.assertAlmostEqual(skewed(10000.0, sk), 9500.0)
        self.assertAlmostEqual(skewed(30000.0, sk), 30000.0)    # the step catches up exactly
        self.assertAlmostEqual(skewed(45000.0, sk), 44250.0)


if __name__ == "__main__":
    unittest.main()
