"""Strategy B helpers: expected outpost prices and the best affordable target set (pure functions)."""
from __future__ import annotations

from itertools import combinations


def expected_price_frac(v_pct: float, hist: list[tuple[float, float]], prior: float, k: int, window: float) -> float:
    """Expected price / starting cash of an outpost whose value percentile on the map is v_pct: the median price
    of the k closest observed outposts (value percentile, price share) within `window`; `prior` with fewer than
    two such observations."""
    near = sorted((abs(p - v_pct), f) for p, f in hist if abs(p - v_pct) <= window)[:k]
    if len(near) < 2:
        return prior
    xs = sorted(f for _, f in near)
    return xs[len(xs) // 2]


def best_target(cands: dict[int, tuple[float, int]], free: int, slots: int, max_share: float) -> set[int]:
    """cands[sid] = (value, expected price). The most valuable set of up to `slots` (1 or 2) outposts whose
    expected prices sum to at most `free`, none above max_share * free. Empty when nothing fits."""
    ok = {s: vp for s, vp in cands.items() if vp[1] <= max_share * free}
    best: tuple[float, set[int]] = (-1.0, set())
    for s, (v, _) in ok.items():
        if v > best[0]:
            best = (v, {s})
    if slots >= 2:
        for a, b in combinations(ok, 2):
            if ok[a][1] + ok[b][1] <= free and ok[a][0] + ok[b][0] > best[0]:
                best = (ok[a][0] + ok[b][0], {a, b})
    return best[1]
