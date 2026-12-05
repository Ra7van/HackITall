"""Pure auction budget math (no I/O): share of free cash, quality, desperation and bid amount."""
from __future__ import annotations


def progress_share(progress: float, need: int, cfg) -> float:
    start = cfg.ab_share_start_first if need >= 2 else cfg.ab_share_start_last
    p = max(0.0, min(1.0, progress))
    return max(0.0, min(1.0, start + (1.0 - start) * p))


def quality_mult(q: float, cfg) -> float:
    q = max(0.0, min(1.0, q))
    return cfg.ab_quality_min + (cfg.ab_quality_max - cfg.ab_quality_min) * q


def desperation(held: int, total_need: int, progress: float, lost_bids: int, cfg) -> float:
    deficit = max(0.0, total_need * max(0.0, min(1.0, progress)) - held)
    return max(0.0, min(1.0, cfg.ab_desp_deficit * deficit + cfg.ab_desp_loss * lost_bids))


def adaptive_share(progress: float, need: int, q: float, d: float, cfg) -> float:
    return max(0.0, min(1.0, progress_share(progress, need, cfg) * quality_mult(q, cfg) * (1.0 + d)))


def skip_threshold(base: float, d: float) -> float:
    return base * (1.0 - max(0.0, min(1.0, d)))


def bid_amount(pred: int, cap: int, d: float, inc: int, min_bid: int) -> int:
    d = max(0.0, min(1.0, d))
    x = pred + inc + d * (cap - pred - inc)
    return int(max(min_bid, min(cap, int(x))))


def top_store_cap(q: float, balance: int, b0: int, held: int, need: int, cfg) -> int:
    """Cap allowed for a top store: up to ab_top_share of the starting cash, but always leaving the minimum
    working capital per store we will own (reserve_min_frac of the starting cash each)."""
    if q < cfg.ab_top_quality or b0 <= 0:
        return 0
    keep = int(cfg.reserve_min_frac * b0 * (held + need))
    return max(0, min(int(cfg.ab_top_share * b0), balance - keep))
