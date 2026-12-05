"""Pricing engine: freeze / calibration / MPC over the rating dynamics / endgame / overflow dump."""
from __future__ import annotations

import logging

from .model import RuleParams, SimStore, simulate

log = logging.getLogger("pricing")


class PricingEngine:
    def __init__(self, world, est, cfg, params: RuleParams, supply, logger) -> None:
        self.w = world
        self.est = est
        self.cfg = cfg
        self.p = params
        self.supply = supply
        self.jlog = logger
        self.last_choice: dict[int, dict] = {}
        self.adaptive_h = float(min(cfg.mpc_horizon_start, cfg.mpc_horizon_max))
        self.tick_ms_est: float | None = None   # set by the bot from observed tick spacing
        self.rtt_ms_est: float = 50.0

    def budget_ms(self) -> float:
        if self.cfg.mpc_budget_auto and self.tick_ms_est:
            b = self.cfg.mpc_budget_frac * self.tick_ms_est - 4.0 * self.rtt_ms_est
            return max(120.0, min(1500.0, b))
        return self.cfg.mpc_time_budget_ms

    # ------------------------------------------------------------------ public
    def decide(self) -> tuple[dict[int, int], dict[int, int]]:
        """Return (price per store, demand forecast per store for next tick at that price)."""
        import time as _time
        t_start = _time.perf_counter()
        prices: dict[int, int] = {}
        forecasts: dict[int, int] = {}
        t = self.w.tick
        try:
            return self._decide(prices, forecasts, t)
        finally:
            ms = (_time.perf_counter() - t_start) * 1000
            if self.cfg.mpc_full_horizon:
                # keep the decision inside the time budget by adapting the horizon
                budget = self.budget_ms()
                if ms > budget:
                    self.adaptive_h = max(40.0, self.adaptive_h * 0.8)
                elif ms < 0.5 * budget:
                    self.adaptive_h = min(float(self.cfg.mpc_horizon_max), self.adaptive_h * 1.1)

    def _decide(self, prices, forecasts, t):
        ratings = {sid: s.rating for sid, s in self.w.stores.items()}
        u = self.supply.unit_cost()
        R = self.est.reservation
        end = self.supply.horizon_end
        for sid in self.w.my_store_ids():
            mk = self.w.my_market.get(sid, {})
            inv = int(mk.get("inv", 0))
            shelf = int(mk.get("shelf") or self.w.stores[sid].shelf or 10**6)
            in1 = self.supply.inflow(sid, t + 1)
            avail = inv + max(0, min(in1, shelf - inv))
            in2 = self.supply.inflow(sid, t + 2)
            if avail <= 0:
                prices[sid] = self.cfg.freeze_price
                # forecast demand at the price we will use once stock arrives
                p_future = self._static_opt(u, R)
                forecasts[sid] = self.est.willing_for(sid, p_future, t + 1, ratings)
                self.jlog("price", store=sid, price=prices[sid], mode="freeze_nostock", avail=avail)
                continue
            remaining = end - t
            endgame_ticks = max(5, int(self.cfg.endgame_frac * end))
            if remaining <= endgame_ticks:
                p, mode = self._endgame_price(sid, avail, u, R, remaining, ratings)
            else:
                caps = None
                if self.cfg.mpc_stock_aware:
                    # the next tick can only sell what is on the shelf after delivery; the one after
                    # only leftover + already contracted inflow; later the supply planner can adapt
                    cur = self.w.my_prices.get(sid)
                    w_cur = self.est.willing_for(sid, cur, t + 1, ratings) if cur and cur < self.cfg.freeze_price else 0
                    cap2 = min(shelf, max(0, avail - w_cur) + max(0, in2))
                    caps = [avail, max(cap2, 0), shelf]
                p, mode = self._mpc_price(sid, u, R, remaining, ratings, caps)
                if not self.est.calibrated and t < 20 and p < self.cfg.freeze_price:
                    # small deterministic perturbation for identifiability of (dpc, R)
                    k = (t + sid) % 3
                    p = int(round(p * (0.94, 1.0, 1.06)[k]))
            if self.cfg.rating_floor and p < self.cfg.freeze_price and remaining > endgame_ticks:
                p2, why = self.rating_floor_price(sid, p, avail, u, remaining, end, ratings)
                if p2 < p:
                    p, mode = p2, mode + "+rfloor"
                    self.jlog("rating_floor", store=sid, **why)
            if self.cfg.rating_contest and p < self.cfg.freeze_price and remaining > endgame_ticks:
                p2, why = self.contest_price(sid, p, avail, u, t, end, ratings)
                if p2 < p:
                    p, mode = p2, mode + "+contest"
                    self.jlog("rating_contest", store=sid, **why)
            # overflow guard: leftover after tomorrow's shopping + the delivery after it > shelf
            # => paid goods would be discarded; sell a bit more (bounded discount)
            if p < self.cfg.freeze_price and remaining > endgame_ticks:
                w_p = self.est.willing_for(sid, p, t + 1, ratings)
                leftover = max(0, avail - w_p)
                excess = leftover + in2 - shelf
                if excess > 0.15 * shelf:
                    p2 = self._price_for_volume(sid, w_p + excess, ratings, lo=max(1.0, u * 1.1, 0.85 * p))
                    if p2 < p:
                        p, mode = p2, mode + "+dump"
            p = int(max(1, min(p, self.cfg.freeze_price)))
            prices[sid] = p
            forecasts[sid] = min(self.est.willing_for(sid, p, t + 1, ratings), shelf) \
                if p < self.cfg.freeze_price else 0
            self.jlog("price", store=sid, price=p, mode=mode, avail=avail, u=round(u, 2), R=round(R, 2),
                      dpc=round(self.est.dpc, 3), fc=forecasts[sid])
        return prices, forecasts

    # ------------------------------------------------------------------ rating floor
    def rating_floor_price(self, sid, p, avail, u, remaining, end, ratings) -> tuple[int, dict]:
        """Cap the price so our rating climbs until it is just above the best rival in our zones.

        Customers split by rating, so being the best-rated store in a zone matters; being far above the
        next one does not. While below target, price a bit under the zone average (the price signal is
        what moves the rating), never below cost and never so low that we would run out of stock
        (a stockout costs far more rating than the price earns)."""
        if remaining <= self.cfg.rf_stop_frac * max(1, end):
            return p, {}
        mine = set(self.w.my_store_ids())
        zones = list(self.w.stores[sid].zones)
        rivals = [ratings.get(m, self.w.stores[m].rating) for z in zones for m in self.w.zone_owned_members(z)
                  if m not in mine]
        if not rivals:
            return p, {}
        rmax = float(getattr(self.p, "rmax", 5.0))
        target = min(rmax, max(rivals) + self.cfg.rf_delta)
        ours = float(ratings.get(sid, self.w.stores[sid].rating))
        if ours >= target:
            return p, {}
        avgs = [self.est.zone_avg[z] for z in zones if self.est.zone_avg.get(z)]
        if not avgs:
            return p, {}
        avg = min(avgs)
        floor = max(avg * (1 - self.cfg.rf_max_undercut), u * self.cfg.price_floor_markup)
        cap = max(avg * (1 - self.cfg.rf_undercut), floor)
        q = int(cap)
        if q >= p:
            return p, {}
        if self.est.willing_for(sid, q, self.w.tick + 1, ratings) > avail:
            fit = self._price_for_volume_max(sid, avail, ratings)
            if fit is None:
                return p, {}
            q = max(q, fit)
        if q >= p:
            return p, {}
        return q, dict(ours=round(ours, 3), target=round(target, 3), best_rival=round(max(rivals), 3),
                       avg=round(avg, 1), mpc=p, price=q)

    # ------------------------------------------------------------------ contested-zone rating
    def contest_price(self, sid, p, avail, u, t, end, ratings) -> tuple[int, dict]:
        """Customers split by rating only among the stores of a zone, so rating is worth something only where
        we have competitors. There, (a) early in the game price slightly under the zone average when the zone
        is crowded, so our rating climbs faster than with service alone (winners of game 15 sat 3-7% under the
        average until rating 5); (b) never price above the zone average while a rival is rated higher (game 15:
        we ended above the average with a lower rating and lost share). A gentler rule than rating_floor,
        which undercut by up to 15% and lost; never below cost markup, never into a stockout."""
        mine = set(self.w.my_store_ids())
        zones = list(self.w.stores[sid].zones)
        rivals = [m for z in zones for m in self.w.zone_owned_members(z) if m not in mine]
        if not rivals:
            return p, {}
        avgs = [self.est.zone_avg[z] for z in zones if self.est.zone_avg.get(z)]
        if not avgs:
            return p, {}
        avg = min(avgs)
        ours = float(ratings.get(sid, self.w.stores[sid].rating))
        best = max(float(ratings.get(m, self.w.stores[m].rating)) for m in rivals)
        rmax = float(getattr(self.p, "rmax", 5.0))
        cap = None
        rule = ""
        crowded = max(sum(1 for m in self.w.zone_owned_members(z) if m not in mine) for z in zones)
        if (t < self.cfg.contest_frac * max(1, end) and crowded >= self.cfg.contest_min_rivals
                and ours < rmax - 1e-6):
            cap, rule = avg * (1.0 - self.cfg.contest_undercut), "early"
        if ours < best - self.cfg.contest_behind:
            if cap is None or avg < cap:
                cap, rule = avg, "behind"
        if cap is None:
            return p, {}
        q = int(max(cap, u * self.cfg.price_floor_markup))
        if q >= p:
            return p, {}
        if self.est.willing_for(sid, q, self.w.tick + 1, ratings) > avail:
            fit = self._price_for_volume_max(sid, avail, ratings)
            if fit is None:
                return p, {}
            q = max(q, fit)
        if q >= p:
            return p, {}
        return q, dict(rule=rule, ours=round(ours, 3), best_rival=round(best, 3), avg=round(avg, 1),
                       rivals=crowded, mpc=p, price=q)

    # ------------------------------------------------------------------ helpers
    def _static_opt(self, u: float, R: float) -> int:
        return int(round((R + u) / 2.0))

    def _price_for_volume(self, sid: int, volume: int, ratings, lo: float) -> int:
        R = self.est.reservation
        best = int(R)
        for p in range(int(R), int(lo) - 1, -1):
            if self.est.willing_for(sid, p, self.w.tick + 1, ratings) >= volume:
                best = p
                break
            best = p
        return max(int(lo), best)

    def _price_for_volume_max(self, sid: int, volume: int, ratings) -> int | None:
        """Lowest integer price whose willing demand is <= volume."""
        R = self.est.reservation
        for p in range(1, int(R) + 2):
            if self.est.willing_for(sid, p, self.w.tick + 1, ratings) <= volume:
                return p
        return None

    def _endgame_price(self, sid, avail, u, R, remaining, ratings) -> tuple[int, str]:
        # stock already on the shelf is worth c_min at the end; replacement costs u before that.
        # From the earliest possible end on, every tick may be the last one.
        p_lo = self.supply.p_lo or self.supply.horizon_end
        might_end = self.w.tick + 1 >= p_lo or remaining <= 2
        unit_value = self.w.c_min if might_end else u
        if might_end:
            remaining = 1
        best_p, best_v = None, -1e18
        lo = max(1, int(unit_value * 0.8))
        for p in range(lo, int(R) + 1):
            w = self.est.willing_for(sid, p, self.w.tick + 1, ratings)
            sold = min(w, avail) if remaining <= 2 else w
            v = (p - unit_value) * sold
            if v > best_v:
                best_v, best_p = v, p
        return int(best_p or self._static_opt(u, R)), "endgame"

    def _build_sim(self, sid: int, u: float, ratings) -> tuple[list[SimStore], dict[int, int]]:
        zones = set(self.w.stores[sid].zones)
        mine = set(self.w.my_store_ids())
        zone_pop = {z: self.w.zones[z].pop for z in zones}
        stores: list[SimStore] = []
        seen = set()
        for z in zones:
            for m in self.w.zone_owned_members(z):
                if m in seen:
                    continue
                seen.add(m)
                mz = [x for x in self.w.stores[m].zones if x in zones]
                if m in mine:
                    price = self.w.my_prices.get(m, self._static_opt(u, self.est.reservation))
                    if price >= self.cfg.freeze_price:
                        price = self._static_opt(u, self.est.reservation)
                    shelf = self.w.stores[m].shelf or None
                    stores.append(SimStore(m, mz, ratings.get(m, 3.0), float(price), 1.0, True, u,
                                           cap_units=shelf))
                else:
                    rp, fill, dark = self.est.rival_view(m)
                    if dark:
                        rp = self.est.reservation * 2
                    stores.append(SimStore(m, mz, ratings.get(m, 3.0), float(rp), max(0.0, min(1.0, fill)),
                                           False, 0.0, 0.0, max(self.w.c_min * 1.05, 1.0)))
        return stores, zone_pop

    def _mpc_price(self, sid, u, R, remaining, ratings, caps=None) -> tuple[int, str]:
        stores, zone_pop = self._build_sim(sid, u, ratings)
        if self.cfg.mpc_full_horizon:
            H = max(5, min(self.cfg.mpc_horizon_max, remaining, int(self.adaptive_h)))
        else:
            H = max(5, min(self.cfg.mpc_horizon, remaining))
        tail = max(0, remaining - H)
        lo = max(1.0, u * self.cfg.price_floor_markup)
        hi = max(lo + 1, R * self.cfg.price_ceiling_frac)
        n = max(4, self.cfg.mpc_grid)
        if self.cfg.mpc_refine:
            n = max(5, n // 2)
        step = (hi - lo) / (n - 1)
        cands = sorted({int(round(lo + (hi - lo) * i / (n - 1))) for i in range(n)})
        cur = self.w.my_prices.get(sid)
        if cur and lo <= cur <= hi:
            cands.append(int(cur))
        shelf = self.w.stores[sid].shelf
        if shelf:
            # scarcity price: the lowest price at which willing demand fits on the shelf
            p_cap = self._price_for_volume_max(sid, shelf, ratings)
            if p_cap and lo <= p_cap <= hi:
                cands.extend([p_cap, p_cap + 1, p_cap + 2])
        if self.cfg.defend_freeze:
            cands.append(self.cfg.freeze_price)
        others = [s for s in stores if s.sid != sid and s.ours]

        def evaluate(price: int) -> float:
            total = 0.0
            for reactive, weight in ((0.0, 1 - self.cfg.rival_reactivity), (0.6, self.cfg.rival_reactivity)):
                if weight <= 0:
                    continue
                for s in stores:
                    if not s.ours:
                        s.reactive = reactive
                sim_price = price if price < self.cfg.freeze_price else R * 2
                ss = []
                for s in stores:
                    s2 = SimStore(**{**s.__dict__, "zones": list(s.zones)})
                    if s2.sid == sid:
                        s2.price = float(sim_price)
                    ss.append(s2)
                cap_ov = {sid: caps} if caps else None
                if price >= self.cfg.freeze_price:
                    # frozen for a while, then back to the static optimum: approximate as freeze 10 ticks
                    over = {sid: [R * 2] * 10 + [float(self._static_opt(u, R))]}
                    res = simulate(ss, zone_pop, self.p, R, H, price_override=over, cap_override=cap_ov)
                else:
                    res = simulate(ss, zone_pop, self.p, R, H, cap_override=cap_ov)
                val = res.profit.get(sid, 0.0) + sum(res.profit.get(o.sid, 0.0) for o in others)
                tail_v = (res.last_profit.get(sid, 0.0) + sum(res.last_profit.get(o.sid, 0.0) for o in others))
                total += weight * (val + self.cfg.mpc_terminal_weight * tail_v * tail)
            return total

        cache: dict[int, float] = {}

        def ev(c: int) -> float:
            if c not in cache:
                cache[c] = evaluate(c)
            return cache[c]

        for c in cands:
            ev(c)
        if self.cfg.mpc_refine:
            top = max((c for c in cache if c < self.cfg.freeze_price), key=lambda c: cache[c], default=None)
            if top is not None:
                for d in (-2 * step / 3, -step / 3, step / 3, 2 * step / 3):
                    c = int(round(top + d))
                    if lo <= c <= hi:
                        ev(c)
        scored = [(v, c) for c, v in cache.items()]
        scored.sort(reverse=True)
        best_v, best_p = scored[0]
        mode = "mpc"
        if cur is not None and cur < self.cfg.freeze_price:
            cur_v = next((v for v, c in scored if c == cur), None)
            if cur_v is not None:
                if self.cfg.price_hold_ticks > 0:
                    # hold only when the gain is worth less than a fraction of one tick's profit: the
                    # relative rule on a whole-horizon value froze prices for most of the game
                    per_tick = abs(cur_v) / max(1, remaining)
                    hold = best_v - cur_v <= self.cfg.price_hold_ticks * per_tick + 1e-9
                else:
                    hold = best_v <= cur_v * (1 + self.cfg.price_change_min_gain) + 1e-9
                if hold:
                    best_p, mode = cur, "mpc_hold"
        if best_p >= self.cfg.freeze_price:
            mode = "mpc_freeze"
        self.last_choice[sid] = {"best": best_p, "value": best_v}
        return int(best_p), mode
