import threading
import time
import unittest
from types import SimpleNamespace

from spicebot.auction import AuctionEngine, RoundPlan
from spicebot.config import BotConfig
from spicebot.timing import DeadlineRtt, now_ms
from spicebot.transport import ApiResult


class FakeRest:
    """Bids take `rtt` ms; the server clock equals our monotonic clock minus `skew`."""

    def __init__(self, rtt=40.0, skew=0.0, ends_at=None):
        self.rtt = rtt
        self.skew = skew
        self.ends_at = ends_at
        self.arrivals = []          # (server_ms at arrival, amount)
        self.pings = 0
        self.deadline_rtt = DeadlineRtt()

    def server_ms(self):
        return now_ms() - self.skew

    def rtt_quantile(self, q, default=40.0):
        return self.rtt

    def ping_bid(self, n):
        self.pings += n
        return [self.rtt] * n

    def bid(self, round_id, amount, timeout=2.0):
        time.sleep(self.rtt / 2000.0)
        arr = self.server_ms()
        self.arrivals.append((arr, amount))
        time.sleep(self.rtt / 2000.0)
        if self.ends_at is not None and arr > self.ends_at:
            return ApiResult(400, {}, "ROUND_EXPIRED", "expired", rtt_ms=self.rtt)
        return ApiResult(200, {}, rtt_ms=self.rtt)


def make(rest, **cfg):
    w = SimpleNamespace(auction_settings={"bidCooldownMs": 300, "pollIntervalMs": 250}, team_name="us",
                        open_rounds={})
    eng = AuctionEngine(w, None, BotConfig(**cfg), rest, lambda *a, **k: None)
    # one perfect clock sample: offset = skew
    t = now_ms()
    eng.clock.add(t, t - rest.skew)
    return eng


class SnipeTest(unittest.TestCase):
    def test_adaptive_bid_lands_before_deadline(self):
        rest = FakeRest(rtt=40.0, skew=12345.0)
        eng = make(rest, clock_sync_v2=True, adaptive_margin=True)
        ends = rest.server_ms() + 1800.0
        rest.ends_at = ends
        plan = RoundPlan(round_id=1, store_id=1, ends_at=ends, cap=500, amount=120)
        eng._snipe(plan)
        self.assertEqual(rest.pings, eng.cfg.am_warm_pings)
        self.assertEqual(len(rest.arrivals), 1)
        arr, amount = rest.arrivals[0]
        self.assertEqual(amount, 120)
        self.assertLess(arr, ends)
        self.assertGreater(arr, ends - 400.0)      # late, but not absurdly early
        self.assertTrue(plan.bid_sent)
        self.assertEqual(rest.deadline_rtt.samples, 1)

    def test_no_pings_when_flag_off(self):
        rest = FakeRest(rtt=20.0)
        eng = make(rest, clock_sync_v2=True, adaptive_margin=False)
        ends = rest.server_ms() + 1700.0
        eng._snipe(RoundPlan(round_id=1, store_id=1, ends_at=ends, cap=500, amount=120))
        self.assertEqual(rest.pings, 0)
        self.assertEqual(len(rest.arrivals), 1)

    def test_two_shot_sends_early_then_last_moment(self):
        rest = FakeRest(rtt=30.0)
        eng = make(rest, clock_sync_v2=True, adaptive_margin=True, two_shot=True)
        ends = rest.server_ms() + 2500.0
        rest.ends_at = ends
        plan = RoundPlan(round_id=1, store_id=1, ends_at=ends, cap=500, amount=200, pred=150, two_shot=True)

        # after the first shot a rival outbids us; the main shot must top it
        def rival():
            while len(rest.arrivals) < 1:
                time.sleep(0.005)
            with eng.lock:
                eng.round_state[1] = {"status": "OPEN", "currentHighBid": 300, "currentLeader": "them"}
        th = threading.Thread(target=rival)
        th.start()
        eng._snipe(plan)
        th.join()
        self.assertEqual(len(rest.arrivals), 2)
        (a1, x1), (a2, x2) = rest.arrivals
        self.assertEqual(x1, 151)                     # pred + increment
        self.assertEqual(x2, 301)                     # current high + increment
        self.assertGreaterEqual(a2 - a1, eng.cooldown_ms() - 5)
        self.assertLess(a2, ends)

    def test_leader_does_not_rebid(self):
        rest = FakeRest(rtt=20.0)
        eng = make(rest, clock_sync_v2=True)
        eng.round_state[1] = {"status": "OPEN", "currentHighBid": 100, "currentLeader": "us"}
        eng._snipe(RoundPlan(round_id=1, store_id=1, ends_at=rest.server_ms() + 600.0, cap=500, amount=120))
        self.assertEqual(rest.arrivals, [])

    def test_over_cap_skips(self):
        rest = FakeRest(rtt=20.0)
        eng = make(rest, clock_sync_v2=True)
        eng.round_state[1] = {"status": "OPEN", "currentHighBid": 600, "currentLeader": "them"}
        eng._snipe(RoundPlan(round_id=1, store_id=1, ends_at=rest.server_ms() + 600.0, cap=500, amount=120))
        self.assertEqual(rest.arrivals, [])

    def test_pings_alone_never_shorten_the_lead(self):
        rest = FakeRest(rtt=5.0)
        eng = make(rest, clock_sync_v2=True, adaptive_margin=True)
        rest.deadline_rtt.seed(5.0)
        plan = RoundPlan(round_id=1, store_id=1, ends_at=rest.server_ms() + 5000.0, cap=500, amount=120)
        base = rest.rtt_quantile(0.95) + eng.cfg.snipe_margin_ms
        self.assertGreaterEqual(eng._send_lead_ms(plan), base)
        rest.deadline_rtt.on_bid(5.0, expired=False)
        self.assertLess(eng._send_lead_ms(plan), base)

    def test_quiet_window(self):
        rest = FakeRest()
        eng = make(rest, clock_sync_v2=True)
        now = rest.server_ms()
        eng.w.open_rounds = {1: {"endsAtEpochMs": now + 500}}
        self.assertTrue(eng.in_quiet_window())
        eng.w.open_rounds = {1: {"endsAtEpochMs": now + 5000}}
        self.assertFalse(eng.in_quiet_window())

    def test_missed_snipe_is_logged_and_widens_lead(self):
        rest = FakeRest(rtt=20.0)
        eng = make(rest, clock_sync_v2=True, adaptive_margin=True, clock_drift_v3=True)
        logged = []
        eng.jlog = lambda kind, **kw: logged.append((kind, kw))
        rest.deadline_rtt.on_bid(20.0, expired=False)
        before = rest.deadline_rtt.reserve
        plan = RoundPlan(round_id=7, store_id=1, ends_at=rest.server_ms() + 400.0, cap=500, amount=120)

        def close_early():                       # the round closes before our (mis-timed) wake-up
            time.sleep(0.05)
            with eng.lock:
                eng.round_state[7] = {"status": "CLOSED"}
            plan.done = True
        th = threading.Thread(target=close_early)
        th.start()
        eng._snipe(plan)
        th.join()
        self.assertEqual(rest.arrivals, [])
        kinds = [k for k, _ in logged]
        self.assertIn("snipe_missed", kinds)
        self.assertEqual(eng.snipes_missed, 1)
        self.assertGreater(rest.deadline_rtt.reserve, before)

    def test_missed_snipe_does_not_touch_lead_when_flag_off(self):
        rest = FakeRest(rtt=20.0)
        eng = make(rest, clock_sync_v2=True, adaptive_margin=True, clock_drift_v3=False)
        before = rest.deadline_rtt.reserve
        plan = RoundPlan(round_id=8, store_id=1, ends_at=rest.server_ms() + 300.0, cap=500, amount=120)
        plan.done = True
        eng._snipe(plan)
        self.assertEqual(rest.deadline_rtt.reserve, before)
        self.assertEqual(eng.snipes_missed, 1)        # still logged: silent misses hid the game-15 bug


class BidLogTest(unittest.TestCase):
    """The bid record carries the high bid and leader we saw, so overpay (price - best rival bid) is measurable."""

    def _run(self, v2):
        rest = FakeRest(rtt=20.0)
        logs = []
        eng = make(rest, clock_sync_v2=True, adaptive_margin=False)
        eng.jlog = lambda kind, **kw: logs.append((kind, kw))
        ends = rest.server_ms() + 1200.0
        eng.round_state[7] = {"status": "OPEN", "currentHighBid": 4000, "currentLeader": "rival"}
        plan = RoundPlan(round_id=7, store_id=1, ends_at=ends, cap=50_000, amount=50_000 if not v2 else 1,
                         v2=v2, m=0.3)
        eng._snipe(plan)
        return [kw for kind, kw in logs if kind == "bid"]

    def test_full_cap_bid_logs_what_it_saw(self):
        bids = self._run(v2=False)
        self.assertEqual(len(bids), 1)
        b = bids[0]
        self.assertEqual((b["amount"], b["high_seen"], b["leader_seen"], b["cap"], b["m"]),
                         (50_000, 4000, "rival", 50_000, None))

    def test_amount_v2_bid_logs_markup(self):
        b = self._run(v2=True)[0]
        self.assertEqual((b["amount"], b["high_seen"], b["m"]), (5200, 4000, 0.3))   # ceil(4000 * 1.3)

    def test_empty_round_logs_zero_high(self):
        rest = FakeRest(rtt=20.0)
        logs = []
        eng = make(rest, clock_sync_v2=True, adaptive_margin=False)
        eng.jlog = lambda kind, **kw: logs.append((kind, kw))
        ends = rest.server_ms() + 1200.0
        eng._snipe(RoundPlan(round_id=8, store_id=1, ends_at=ends, cap=9000, amount=9000))
        b = [kw for kind, kw in logs if kind == "bid"][0]
        self.assertEqual((b["high_seen"], b["leader_seen"]), (0, None))


if __name__ == "__main__":
    unittest.main()
