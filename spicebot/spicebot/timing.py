"""Deadline timing: a smooth local clock, server clock tracking and a TCP-style send-lead estimator.

Seen on 5 Dec 2026: a laptop's wall clock drifted ~4% against the server and was stepped back every
~25-30 s (a ~1 s sawtooth). Taking the minimum offset over many rounds then picked the extreme and every
bid left ~1 s too early. Here the local side uses a monotonic clock and the server side is tracked with a
short linear fit that restarts when the offset jumps.
"""
from __future__ import annotations

import time

_EPOCH0_MS = time.time() * 1000.0
_MONO0 = time.monotonic()


def now_ms() -> float:
    """Epoch-like milliseconds that never jump (monotonic, anchored once at import)."""
    return _EPOCH0_MS + (time.monotonic() - _MONO0) * 1000.0


class ClockSync:
    """Tracks d = local_ms - server_ms from (local receive time, server time) samples.

    Samples come from round-open events (server time = endsAt - roundDuration), so each one includes the
    one-way delay of that event. Within a segment the offset is a line (clock rate drift); the prediction is
    the lower envelope, i.e. the least-delayed sample projected to now. The drift rate is a physical property
    of the two clocks, so it carries over to the next segment. A sample far from the prediction (a clock step)
    starts a new segment at once.
    """

    def __init__(self, jump_ms: float = 250.0, window: int = 6, max_slope: float = 0.1) -> None:
        self.jump_ms = jump_ms
        self.window = window
        self.max_slope = max_slope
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

    def add(self, local_ms: float, server_ms: float) -> None:
        d = local_ms - server_ms
        pred = self._predict(local_ms)
        if pred is not None and abs(d - pred) > self.jump_ms:
            self.seg = []
            self.resets += 1
        self.seg.append((local_ms, d))
        del self.seg[:-self.window]
        if len(self.seg) >= 2 and self.seg[-1][0] - self.seg[0][0] >= 500.0:
            self.slope = self._fit()

    def offset(self, local_ms: float) -> float | None:
        return self._predict(local_ms)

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
