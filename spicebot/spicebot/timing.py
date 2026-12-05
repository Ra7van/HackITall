"""Deadline timing: a smooth local clock, server clock tracking and a TCP-style send-lead estimator.

Seen on 5 Dec 2026 (practice games): the SERVER's wall clock ran ~5% fast and was stepped back ~1-1.5 s
every ~30 s (a sawtooth). It was first blamed on our laptop, but in game 15 our wall and monotonic clocks
agreed all game while the server's ticks (scheduled on its wall clock) reached us every ~1.9 s with a
~3.4 s gap every ~17 ticks. Taking the minimum offset over many rounds picked the extreme and every bid left
~1 s too early; the first fit then reset on every round (the drift between two rounds, ~490 ms, exceeded the
jump threshold), never learned the drift, and in 2 of 3 rounds woke up after the round had closed.
Here the local side uses a monotonic clock and the server side is tracked with a short linear fit. With
drift_aware, only an upward jump (server clock stepped back) or an implausibly large downward one restarts
the fit; a steady decrease is drift and is learned.

For tests only: SPICE_CLOCK_SKEW="rate,period_ms,step_ms" distorts now_ms() (e.g. "-0.05,30000,1500" makes
the server look 5% fast with a 1.5 s step every 30 s, like the practice server).
"""
from __future__ import annotations

import os
import time

_EPOCH0_MS = time.time() * 1000.0
_MONO0 = time.monotonic()


def _parse_skew(raw: str | None) -> tuple[float, float, float] | None:
    if not raw:
        return None
    try:
        rate, period, step = (float(x) for x in raw.split(","))
    except ValueError:
        return None
    if period <= 0 or not -0.5 < rate < 0.5:
        return None
    return rate, period, step


_SKEW = _parse_skew(os.environ.get("SPICE_CLOCK_SKEW"))


def skewed(elapsed_ms: float, skew: tuple[float, float, float] | None) -> float:
    """Local clock reading after elapsed_ms of real time under a (rate, period, step) distortion."""
    if not skew:
        return elapsed_ms
    rate, period, step = skew
    return elapsed_ms * (1.0 + rate) + step * int(elapsed_ms // period)


def now_ms() -> float:
    """Epoch-like milliseconds that never jump (monotonic, anchored once at import)."""
    return _EPOCH0_MS + skewed((time.monotonic() - _MONO0) * 1000.0, _SKEW)


class ClockSync:
    """Tracks d = local_ms - server_ms from (local receive time, server time) samples.

    Samples come from round-open events (server time = endsAt - roundDuration), so each one includes the
    one-way delay of that event. Within a segment the offset is a line (clock rate drift); the prediction is
    the lower envelope, i.e. the least-delayed sample projected to now. The drift rate is a physical property
    of the two clocks, so it carries over to the next segment. A sample far from the prediction (a clock step)
    starts a new segment at once.
    """

    def __init__(self, jump_ms: float = 250.0, window: int = 6, max_slope: float = 0.1,
                 drift_aware: bool = False) -> None:
        self.jump_ms = jump_ms
        self.window = window
        self.max_slope = max_slope
        self.drift_aware = drift_aware
        self.learned = False                           # a drift rate was fitted or seeded at least once
        self.unc_learned = 0.005                       # residual rate error once the drift is known
        self.seg: list[tuple[float, float]] = []      # (local_ms, d)
        self.slope = 0.0                               # last reliable drift rate (ms of d per local ms)
        self.resets = 0

    def _fit(self) -> float:
        seg = self.seg
        if len(seg) < 2 or seg[-1][0] - seg[0][0] < 500.0:
            return self.slope
        n = len(seg)
        mx = sum(p[0] for p in seg) / n
        my = sum(p[1] for p in seg) / n
        sxx = sum((p[0] - mx) ** 2 for p in seg)
        if sxx <= 0:
            return self.slope
        b = sum((p[0] - mx) * (p[1] - my) for p in seg) / sxx
        return max(-self.max_slope, min(self.max_slope, b))

    def _predict(self, local_ms: float) -> float | None:
        if not self.seg:
            return None
        b = self._fit()
        return min(d + b * (local_ms - t) for t, d in self.seg)

    def _is_jump(self, local_ms: float, d: float, pred: float) -> bool:
        if not self.drift_aware:
            return abs(d - pred) > self.jump_ms
        if d - pred > self.jump_ms:
            return True        # server clock stepped back (or a very late event): start over at once
        # a downward move is drift unless it is faster than any plausible clock rate since the last sample
        dt = max(0.0, local_ms - self.seg[-1][0])
        return pred - d > self.jump_ms + self.max_slope * dt

    def add(self, local_ms: float, server_ms: float) -> None:
        d = local_ms - server_ms
        pred = self._predict(local_ms)
        if pred is not None and self._is_jump(local_ms, d, pred):
            self.seg = []
            self.resets += 1
        self.seg.append((local_ms, d))
        del self.seg[:-self.window]
        if len(self.seg) >= 2 and self.seg[-1][0] - self.seg[0][0] >= 500.0:
            self.slope = self._fit()
            self.learned = True

    def uncertainty(self, local_ms: float) -> float:
        """How far the server clock may have moved away from the prediction since the last sample: the
        worst plausible rate while the drift is unknown (first round of a fresh bot), a small residual after."""
        if not self.seg:
            return 0.0
        rate = self.unc_learned if self.learned else self.max_slope
        return rate * max(0.0, local_ms - self.seg[-1][0])

    def offset(self, local_ms: float) -> float | None:
        return self._predict(local_ms)

    def seed_slope(self, slope: float) -> None:
        """Start from a drift rate learned earlier on the same server (the clocks' rates are physical)."""
        if not self.seg and abs(slope) <= self.max_slope:
            self.slope = float(slope)
            self.learned = True

    @property
    def samples(self) -> int:
        return len(self.seg)


class DeadlineRtt:
    """RFC 6298-style smoothed RTT for the bid request, plus a reserve that doubles on a late bid."""

    def __init__(self, alpha: float = 0.125, beta: float = 0.25, reserve_ms: float = 40.0,
                 reserve_max_ms: float = 600.0, reserve_decay_ms: float = 10.0) -> None:
        self.alpha = alpha
        self.beta = beta
        self.reserve_min = reserve_ms
        self.reserve = reserve_ms
        self.reserve_max = reserve_max_ms
        self.reserve_decay = reserve_decay_ms
        self.srtt: float | None = None
        self.rttvar: float | None = None
        self.samples = 0

    def seed(self, rtt_ms: float) -> None:
        if self.samples == 0 and rtt_ms > 0:
            if self.srtt is None:
                self.srtt, self.rttvar = rtt_ms, rtt_ms / 2.0
            else:
                self.srtt = min(self.srtt, rtt_ms)

    def on_bid(self, duration_ms: float, expired: bool) -> None:
        if duration_ms > 0:
            if self.samples == 0:
                self.srtt, self.rttvar = duration_ms, duration_ms / 2.0
            else:
                self.rttvar = (1 - self.beta) * self.rttvar + self.beta * abs(self.srtt - duration_ms)
                self.srtt = (1 - self.alpha) * self.srtt + self.alpha * duration_ms
            self.samples += 1
        if expired:
            self.reserve = min(self.reserve_max, self.reserve * 2.0)
        else:
            self.reserve = max(self.reserve_min, self.reserve - self.reserve_decay)

    def lead_ms(self, k: float) -> float | None:
        if self.srtt is None:
            return None
        return self.srtt + k * self.rttvar + self.reserve


def k_for(d: float, cfg) -> float:
    d = max(0.0, min(1.0, d))
    return cfg.am_k_min + (cfg.am_k_max - cfg.am_k_min) * d


def clamp_lead(lead_ms: float, poll_ms: float, cfg) -> float:
    return max(cfg.snipe_min_lead_ms, min(cfg.am_lead_max_polls * poll_ms, lead_ms))
