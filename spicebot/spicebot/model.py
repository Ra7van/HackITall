"""Exact game formulas (ported 1:1 from the server's SimulationEngine) plus a small
forward simulator used by the pricing engine (MPC).

All rounding follows Java's Math.round, i.e. floor(x + 0.5).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


def jround(x: float) -> int:
    return int(math.floor(x + 0.5))


@dataclass
class RuleParams:
    """Game settings. Only some are visible to players; the rest are estimated."""
    k: float = 3.0                      # demandElasticityK (estimated)
    dpc: float = 1.5                    # demandPerCustomer (estimated)
    target: float = 0.8                 # fulfillmentTarget
    reward: float = 0.02                # fulfillmentRewardScale
    penalty: float = 0.05               # stockoutPenaltyScale
    delta_scale: float = 0.05           # ratingDeltaScale
    rmin: float = 0.5
    rmax: float = 5.0
    cancel_penalty_pct: int = 20

    def fulfillment_delta(self, demanded: int, sold: int) -> float:
        if demanded <= 0:
            return 0.0
        f = sold / demanded
        if f >= self.target:
            return (f - self.target) * self.reward
        return -(self.target - f) * self.penalty

    @property
    def max_fulfillment_bonus(self) -> float:
        return (1.0 - self.target) * self.reward

    @property
    def tolerance_band(self) -> float:
        """How far above the zone average we can price with 100% service and keep rating."""
        return self.max_fulfillment_bonus / self.delta_scale if self.delta_scale > 0 else 0.0


def customers_split(population: int, ratings: list[float]) -> list[int]:
    total = sum(ratings)
    n = len(ratings)
    if n == 0:
        return []
    if total > 0:
        return [jround(population * r / total) for r in ratings]
    return [population // n] * n


def demand_fraction(price: float, reservation: float) -> float:
    if reservation <= 0:
        return 1.0
    return max(0.0, 1.0 - price / reservation)


def willing_units(pool: int, price: float, reservation: float) -> int:
    return jround(pool * demand_fraction(price, reservation))


def allocate_stock(stock: int, demand: list[int]) -> list[int]:
    """Hamilton allocation exactly like the server (largest remainders, ties -> lower index)."""
    n = len(demand)
    alloc = [0] * n
    total = sum(demand)
    if total == 0 or stock <= 0:
        return alloc
    available = min(stock, total)
    leftover = available
    rema = [0] * n
    for i, d in enumerate(demand):
        num = available * d
        alloc[i] = num // total
        leftover -= alloc[i]
        rema[i] = num % total
    order = sorted(range(n), key=lambda i: (-rema[i], i))
    for i in range(leftover):
        alloc[order[i]] += 1
    return alloc


def refund_value(offered: int, qty: int, duration: int, start_tick: int | None, end_tick: int,
                 current_tick: int, penalty_pct: int) -> int:
    if start_tick is None and current_tick >= end_tick:
        return 0
    cost_per_tick = offered * qty
    original = cost_per_tick * duration
    remaining = duration
    if start_tick is not None:
        remaining = max(0, duration - (current_tick - start_tick))
    rem_cost = cost_per_tick * remaining
    pen = (rem_cost // 100) * penalty_pct + (rem_cost % 100) * penalty_pct // 100
    return max(0, min(original, rem_cost - pen))


# --------------------------------------------------------------------------------------
# Forward simulator (a subset of the map: the zones that matter for one decision)
# --------------------------------------------------------------------------------------

@dataclass
class SimStore:
    sid: int
    zones: list[int]
    rating: float
    price: float
    fill: float = 1.0          # fraction of willing demand actually served (stock availability)
    ours: bool = False
    unit_cost: float = 0.0
    reactive: float = 0.0      # 0 = keeps its price, 1 = follows the zone average immediately
    floor_price: float = 0.0   # a reactive rival never goes below this
    cap_units: int | None = None   # max units sellable per tick (shelf / supply limit)
    policy: str = "fixed"          # fixed | ratio_avg (price = ratio * zone avg) | follow (match our price)
    ratio: float = 1.0
    ceil_price: float = 1e9


@dataclass
class SimResult:
    profit: dict[int, float] = field(default_factory=dict)
    last_profit: dict[int, float] = field(default_factory=dict)
    ratings: dict[int, float] = field(default_factory=dict)


def simulate(stores: list[SimStore], zone_pop: dict[int, int], params: RuleParams,
             reservation: float, horizon: int, price_override: dict[int, list[float]] | None = None,
             tolerance: float | None = None, cap_override: dict[int, list[int]] | None = None) -> SimResult:
    """Simulate `horizon` ticks. Our stores always serve `fill` of willing demand at their
    price. Rival stores may react (move toward undercutting the zone average)."""
    st = {s.sid: SimStore(**{**s.__dict__, "zones": list(s.zones)}) for s in stores}
    zone_members: dict[int, list[int]] = {}
    for s in st.values():
        for z in s.zones:
            if z in zone_pop:
                zone_members.setdefault(z, []).append(s.sid)
    res = SimResult(profit={sid: 0.0 for sid in st}, last_profit={sid: 0.0 for sid in st})
    last_avg: dict[int, float] = {}
    tol = params.tolerance_band if tolerance is None else tolerance
    for t in range(horizon):
        if price_override:
            for sid, seq in price_override.items():
                if sid in st and seq:
                    st[sid].price = seq[min(t, len(seq) - 1)]
        if cap_override:
            for sid, seq in cap_override.items():
                if sid in st and seq:
                    st[sid].cap_units = seq[min(t, len(seq) - 1)]
        # learned rival policies
        our_prices = [s.price for s in st.values() if s.ours]
        our_p = sum(our_prices) / len(our_prices) if our_prices else None
        for s in st.values():
            if s.ours:
                continue
            if s.policy == "ratio_avg":
                avgs = [last_avg[z] for z in s.zones if z in last_avg]
                if avgs:
                    s.price = min(s.ceil_price, max(s.floor_price, s.ratio * sum(avgs) / len(avgs)))
            elif s.policy == "follow" and our_p is not None:
                s.price = min(s.ceil_price, max(s.floor_price, s.ratio * our_p))
        # reactive rivals: keep within the tolerance band of the last zone average, never below floor
        for s in st.values():
            if s.ours or s.reactive <= 0 or s.policy != "fixed":
                continue
            avgs = [last_avg[z] for z in s.zones if z in last_avg]
            if not avgs:
                continue
            a = sum(avgs) / len(avgs)
            if s.price > a * (1.0 + tol * 0.5):
                target = max(s.floor_price, a * (1.0 - 0.02))
                s.price = s.price + s.reactive * (target - s.price)
        # shopping
        willing_by_store: dict[int, int] = {sid: 0 for sid in st}
        pools_by_store: dict[int, int] = {sid: 0 for sid in st}
        sold_zone: dict[int, list[tuple[int, int, float]]] = {}
        per_store_zone_willing: dict[int, list[tuple[int, int]]] = {sid: [] for sid in st}
        for z, members in zone_members.items():
            ratings = [st[m].rating for m in members]
            cust = customers_split(zone_pop[z], ratings)
            for m, c in zip(members, cust):
                pool = jround(c * params.dpc)
                w = willing_units(pool, st[m].price, reservation)
                per_store_zone_willing[m].append((z, w))
                willing_by_store[m] += w
                pools_by_store[m] += pool
        for sid, s in st.items():
            sold_total = 0
            wtot = willing_by_store[sid]
            scale = 1.0
            if s.cap_units is not None and wtot > s.cap_units:
                scale = s.cap_units / wtot if wtot > 0 else 0.0
            for z, w in per_store_zone_willing[sid]:
                eff = s.fill * scale
                sold = int(w * eff) if eff < 1.0 else w
                if sold > 0:
                    sold_zone.setdefault(z, []).append((sid, sold, s.price))
                sold_total += sold
            prof = sold_total * (s.price - s.unit_cost) if s.ours else sold_total * s.price
            res.profit[sid] += prof
            res.last_profit[sid] = prof
            s._sold_total = sold_total  # type: ignore[attr-defined]
        # ratings
        price_delta: dict[int, float] = {}
        for z, sales in sold_zone.items():
            if len({x[0] for x in sales}) < 2:
                continue
            units = sum(x[1] for x in sales)
            avg = sum(x[1] * x[2] for x in sales) / units
            last_avg[z] = avg
            if avg == 0:
                continue
            for sid, sold, p in sales:
                tot = st[sid]._sold_total  # type: ignore[attr-defined]
                price_delta[sid] = price_delta.get(sid, 0.0) + (sold / tot) * (avg - p) / avg * params.delta_scale
        for sid, s in st.items():
            dem = willing_by_store[sid]
            fd = params.fulfillment_delta(dem, s._sold_total)  # type: ignore[attr-defined]
            s.rating = min(params.rmax, max(params.rmin, s.rating + fd + price_delta.get(sid, 0.0)))
    res.ratings = {sid: s.rating for sid, s in st.items()}
    return res
