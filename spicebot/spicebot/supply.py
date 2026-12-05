"""Supply planning: opening book, contract ladder, supplier choice, queue/overflow handling, endgame."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .transport import RestClient

log = logging.getLogger("supply")


@dataclass
class Pending:
    store_id: int
    supplier_id: int
    qty: int
    offered: int
    duration: int
    submit_tick: int

    @property
    def end_tick(self) -> int:
        return self.submit_tick + self.duration


class SupplyPlanner:
    def __init__(self, world, est, cfg, rest: RestClient, logger) -> None:
        self.w = world
        self.est = est
        self.cfg = cfg
        self.rest = rest
        self.jlog = logger
        self.pending: list[Pending] = []
        self.max_duration: int | None = None
        self.p_lo: int | None = None
        self.p_hi: int | None = None
        self.overflow_streak: dict[int, int] = {}
        self.opened = False
        self.unit_cost_hist: list[float] = []
        self.contested_until: dict[int, int] = {}   # supplier -> tick until which we treat it as crowded

    # ------------------------------------------------------------------ game length
    def probe_duration(self, store_id: int) -> None:
        if not self.w.suppliers:
            return
        sp = min(self.w.suppliers.values(), key=lambda s: s.price)
        r = self.rest.post("/contracts", {"supplierId": sp.id, "storeId": store_id, "quantityPerTick": 1,
                                          "offeredPrice": sp.price, "durationTicks": 100000})
        m = re.search(r"limit of (\d+)", r.message or "")
        if r.ok:
            # should never happen (playingTicks >= 100000); the contract exists and was charged
            self.max_duration = 100000
            self.jlog("probe_unexpected_ok")
            return
        if m:
            x = int(m.group(1))
            self.max_duration = x
            self.p_lo, self.p_hi = self._p_range(x)
        else:
            self.max_duration = max(2, int(self.cfg.assumed_playing_ticks * self.cfg.assumed_contract_fraction))
            self.p_lo, self.p_hi = self.cfg.assumed_playing_ticks, self.cfg.assumed_playing_ticks
        self.jlog("probe", max_duration=self.max_duration, p_lo=self.p_lo, p_hi=self.p_hi, msg=r.message[:120])

    def _p_range(self, x: int) -> tuple[int, int]:
        # limit X = floor(P * f) with f = maxContractDurationFraction (manual default 0.1) => P in [X/f, (X+1)/f).
        # No assumption about the game length itself; if the game outlives this, ensure_end_estimate() extends it.
        f = max(1e-6, min(1.0, self.cfg.assumed_contract_fraction))
        lo = int(round(x / f))
        hi = max(lo, int(round((x + 1) / f)) - 1)
        return lo, hi

    def ensure_end_estimate(self) -> None:
        """If the game outlives our estimate, push it forward (protects against a wrong fraction)."""
        if self.p_hi is not None and self.w.tick >= self.p_hi - 1:
            step = self.max_duration or 10
            self.p_lo = self.w.tick + 1
            self.p_hi = self.w.tick + step
            self.jlog("end_estimate_extended", p_hi=self.p_hi)

    def min_cash(self) -> int:
        b0 = int((self.w.auction_settings or {}).get("startingBalance", 0) or 0)
        return int(self.cfg.min_cash_reserve_frac * b0)

    @property
    def horizon_end(self) -> int:
        return self.p_hi or self.cfg.assumed_playing_ticks

    # ------------------------------------------------------------------ helpers
    def inflow(self, store_id: int, tau: int) -> int:
        tot = 0
        for c in self.w.live_contracts(store_id):
            if c.status == "ACTIVE" and c.end_tick >= tau:
                tot += c.qty
            elif c.status == "QUEUED" and c.end_tick >= tau and tau >= self.w.tick + 2:
                # queue_aware_supply: after a first missed activation the contract still counts (no paying
                # twice while cash is tight); after a second miss it is cancelled for its refund and replaced
                if not self.cfg.queue_aware_supply or self.w.tick - c.submitted_tick < 2:
                    tot += c.qty
        for p in self.pending:
            if p.store_id == store_id and p.end_tick >= tau and tau >= p.submit_tick + 2:
                tot += p.qty
        return tot

    def delivered_at(self, store_id: int, tick: int, contracts_prev, inv_prev: int, shelf: int) -> int:
        q = sum(c.qty for c in contracts_prev if c.store_id == store_id and c.status == "ACTIVE" and c.end_tick >= tick)
        return max(0, min(q, shelf - inv_prev))

    def reconcile_pending(self) -> None:
        """Drop pending submissions that now appear in the contract snapshot (or are too old)."""
        keep = []
        live = list(self.w.contracts.values())
        for p in self.pending:
            match = next((c for c in live if c.store_id == p.store_id and c.supplier_id == p.supplier_id
                          and c.qty == p.qty and c.offered == p.offered and c.duration == p.duration
                          and c.end_tick == p.end_tick and not getattr(c, "_matched", False)), None)
            if match is not None:
                match._matched = True  # type: ignore[attr-defined]
                continue
            if self.w.tick - p.submit_tick >= 2:
                continue
            keep.append(p)
        for c in live:
            if hasattr(c, "_matched"):
                delattr(c, "_matched")
        self.pending = keep

    def _queued_on(self, supplier_id: int) -> int:
        q = sum(c.qty for c in self.w.live_contracts() if c.status == "QUEUED" and c.supplier_id == supplier_id)
        q += sum(p.qty for p in self.pending if p.supplier_id == supplier_id)
        return q

    def unit_cost(self) -> float:
        act = [c for c in self.w.live_contracts() if c.status == "ACTIVE"]
        if act:
            qty = sum(c.qty for c in act)
            cost = sum(c.qty * c.offered * c.duration / max(1, c.duration - 1) for c in act)
            return cost / qty
        return float(self.w.c_min or 1)

    # ------------------------------------------------------------------ ordering
    def _choose_suppliers(self, qty: int, opening: bool, rotate: int = 0) -> list[tuple[object, int, int]]:
        """Return [(supplier, qty_part, offered_price)] covering qty if possible."""
        by_price = sorted(self.w.suppliers.values(), key=lambda s: (s.price, -s.free))
        sups = by_price
        if rotate and by_price:
            cheap = by_price[0].price
            near = [s for s in by_price if s.price <= cheap * (1 + self.cfg.opening_spread_pct)]
            if len(near) > 1:
                r = rotate % len(near)
                near = near[r:] + near[:r]
                sups = near + [s for s in by_price if s not in near]
        out = []
        left = qty
        for s in sups:
            i = by_price.index(s)
            if left <= 0:
                break
            free = s.free - self._queued_on(s.id)
            crowded = self.cfg.queue_aware_supply and self.contested_until.get(s.id, -1) >= self.w.tick
            if crowded:
                free = int(free * 0.5)   # one of our contracts just got stuck here: hidden queue ahead of us
            if opening:
                free = int(free * 0.35)   # everyone piles on at tick 0: be modest per supplier
            else:
                # rivals' queued demand is invisible: only use capacity that is very likely free
                free = int(free / self.cfg.capacity_safety)
            free = int(free * 0.9) - 2
            if free <= 0:
                continue
            part = min(left, free)
            if part < max(3, int(0.15 * qty)) and part < left:
                continue
            offered = s.price
            contested = opening or s.free < 0.35 * s.capacity or crowded
            premium = max(1, int(round(self.cfg.supplier_premium_frac * s.price))) if self.cfg.supplier_premium_frac > 0 else 0
            if contested and premium > 0:
                nxt = next((x.price for x in by_price[i + 1:] if x.price > s.price), s.price + premium)
                offered = min(s.price + premium, nxt + self.cfg.max_premium_over_next)
                offered = max(offered, s.price)
            out.append((s, part, offered))
            left -= part
        return out

    def _submit(self, store_id: int, sup, qty: int, offered: int, duration: int, reason: str) -> bool:
        if qty <= 0 or duration < 2:
            return False
        cost = qty * offered * duration
        avail = self.w.balance - self.min_cash()
        if cost > avail:
            # shorten first, then shrink quantity
            d2 = int(avail // max(1, qty * offered))
            if d2 >= max(2, self.cfg.ladder_min_duration) or (d2 >= 2 and duration < self.cfg.ladder_min_duration):
                duration = min(duration, d2)
            else:
                duration = min(duration, max(2, self.cfg.ladder_min_duration))
                qty = int(avail // max(1, offered * duration))
            if qty <= 0 or duration < 2:
                self.jlog("order_unaffordable", store=store_id, qty=qty, offered=offered, duration=duration,
                          balance=self.w.balance)
                return False
            cost = qty * offered * duration
        r = self.rest.post("/contracts", {"supplierId": sup.id, "storeId": store_id, "quantityPerTick": int(qty),
                                          "offeredPrice": int(offered), "durationTicks": int(duration)})
        self.jlog("order", store=store_id, supplier=sup.id, sp_price=sup.price, qty=qty, offered=offered,
                  duration=duration, cost=cost, status=r.status, code=r.error_code, msg=(r.message or "")[:120],
                  reason=reason)
        if r.ok:
            self.pending.append(Pending(store_id, sup.id, qty, offered, duration, self.w.tick))
            self.w.balance -= cost
            return True
        m = re.search(r"limit of (\d+)", r.message or "")
        if m:
            self.max_duration = int(m.group(1))
        if r.status in (400, 409):
            # supplier data might be stale
            self.w.refresh_suppliers(self.rest)
        return False

    def duration_now(self) -> int:
        x = self.max_duration or max(2, int(self.cfg.assumed_playing_ticks * self.cfg.assumed_contract_fraction))
        return max(0, min(x, self.horizon_end - self.w.tick))

    def order(self, store_id: int, qty: int, reason: str, opening: bool = False, duration: int | None = None,
              rotate: int = 0) -> int:
        d = duration if duration is not None else self.duration_now()
        if d < 2 or qty <= 0:
            return 0
        placed = 0
        for sup, part, offered in self._choose_suppliers(qty, opening, rotate):
            if self._submit(store_id, sup, part, offered, d, reason):
                placed += part
        return placed

    # ------------------------------------------------------------------ opening
    def opening(self, prices: dict[int, int]) -> None:
        """Called once the PLAYING phase starts (tick 0)."""
        mine = self.w.my_store_ids()
        if not mine:
            return
        self.probe_duration(mine[0])
        X = self.max_duration or 10
        tranches = max(1, int(self.cfg.opening_tranches))
        durations = []
        for j in range(tranches):
            d = int(round(X * (tranches - j) / tranches))
            durations.append(max(min(X, self.cfg.ladder_min_duration), d))
        # staggered ladder X, 3/4 X, 1/2 X ...; never so short that the 1-tick activation lag hurts
        d_floor = min(X, max(self.cfg.ladder_min_duration, -(-X // 3)))
        durations = [min(X, max(d_floor, -(-X * (4 - j) // 4))) for j in range(tranches)]
        totals = {}
        for sid in mine:
            shelf = self.w.stores[sid].shelf or 10**6
            p = prices.get(sid) or int((self.est.reservation + self.w.c_min) / 2)
            # the pricing engine usually settles somewhat below the static optimum: size for that
            demand = self.est.willing_for(sid, int(p * self.cfg.opening_price_factor), 1)
            totals[sid] = min(int(demand * (1 + self.cfg.demand_buffer)) + 1, shelf)
        # scale everything to the cash we have (keep a reserve), so both stores get supply
        unit = (self.w.c_min or 1) * (1 + self.cfg.supplier_premium_frac)
        avail = max(0, self.w.balance - self.min_cash())

        def cost_of(ds: list[int]) -> float:
            return sum(totals.values()) * unit * sum(ds) / len(ds)

        scale = min(1.0, avail / cost_of(durations)) if cost_of(durations) > 0 else 1.0
        if scale < 1.0 and self.cfg.opening_cash_floor_duration > 0:
            # cash-limited: a lower floor keeps the per-tick supply up (short contracts are reordered by the
            # ladder later); still at least ladder_min_duration because of the one-tick activation lag
            d_floor = min(X, max(self.cfg.ladder_min_duration, int(self.cfg.opening_cash_floor_duration)))
        if scale < 1.0:
            # shorter contracts first (down to the floor), then less supply
            dscale = max(d_floor / max(durations), scale)
            durations = [max(d_floor, int(d * dscale)) for d in durations]
            scale = min(1.0, avail / cost_of(durations)) if cost_of(durations) > 0 else 1.0
        self.jlog("opening_plan", totals=totals, durations=durations, scale=round(scale, 3), avail=avail)
        for sid in mine:
            total = max(1, int(totals[sid] * scale))
            per = max(1, total // tranches)
            for j, d in enumerate(durations):
                q = per if j < tranches - 1 else total - per * (tranches - 1)
                # each tranche starts at a different near-cheapest supplier: less queue risk at tick 1
                self.order(sid, q, f"opening tranche {j}", opening=True, duration=min(d, self.horizon_end),
                           rotate=j)
        self.opened = True

    # ------------------------------------------------------------------ per tick
    def plan_tick(self, prices: dict[int, int], forecasts: dict[int, int]) -> None:
        t = self.w.tick
        self.ensure_end_estimate()
        self.reconcile_pending()
        self._handle_queued()
        for sid in self.w.my_store_ids():
            mk = self.w.my_market.get(sid, {})
            inv = int(mk.get("inv", 0))
            shelf = int(mk.get("shelf") or self.w.stores[sid].shelf or 10**6)
            d_hat = max(0, forecasts.get(sid, 0))
            in1 = self.inflow(sid, t + 1)
            in2 = self.inflow(sid, t + 2)
            # overflow tracking
            excess1 = inv + in1 - shelf
            if excess1 > max(self.cfg.overflow_cancel_min_units, self.cfg.overflow_cancel_frac * shelf):
                self.overflow_streak[sid] = self.overflow_streak.get(sid, 0) + 1
            else:
                self.overflow_streak[sid] = 0
            if self.overflow_streak.get(sid, 0) >= self.cfg.overflow_cancel_ticks:
                self._cancel_for_overflow(sid, excess1)
            if prices.get(sid, 0) >= self.cfg.freeze_price and d_hat == 0:
                # frozen store: keep what is coming, do not add
                pass
            proj_inv1 = max(0, inv + min(in1, shelf - inv) - d_hat)
            # desired leftover after shopping: a buffer, but never more than the shelf can hold
            target_stock = min(self.cfg.stock_target_ticks * d_hat, max(0.0, shelf - d_hat) * 0.6)
            desired_inflow = d_hat * (1 + self.cfg.demand_buffer) + (target_stock - proj_inv1) / 3.0
            # deliveries above (shelf - expected leftover) are discarded
            desired_inflow = min(desired_inflow, shelf - max(0.0, min(proj_inv1, target_stock)))
            need = desired_inflow - in2
            # endgame: do not buy what cannot be sold before the end
            remaining = self.horizon_end - t
            if remaining <= 1:
                continue
            if need >= max(3, 0.06 * d_hat):
                self.order(sid, int(need), "deficit")

    def _handle_queued(self) -> None:
        t = self.w.tick
        for c in self.w.live_contracts():
            if c.status != "QUEUED":
                continue
            waited = t - c.submitted_tick
            if self.cfg.queue_aware_supply:
                self.contested_until[c.supplier_id] = t + self.cfg.contested_ticks
            # each waited tick loses 1/duration of the contract; cancelling loses penalty% => wait
            # up to penalty% * duration ticks before giving up
            patience = max(self.cfg.queued_patience_ticks,
                           int(self.cfg.queued_wait_frac * self.est.p.cancel_penalty_pct / 100.0 * c.duration))
            if self.cfg.queue_aware_supply:
                # cancel on the second missed activation and buy elsewhere with the refunded cash
                patience = self.cfg.queued_patience_ticks
            if waited <= patience or c.end_tick - t <= 1:
                continue
            sup = self.w.suppliers.get(c.supplier_id)
            if sup and sup.free >= c.qty:
                continue   # should activate next tick
            r = self.rest.delete(f"/contracts/{c.id}")
            self.jlog("cancel_queued", contract=c.id, store=c.store_id, supplier=c.supplier_id, qty=c.qty,
                      waited=waited, status=r.status, code=r.error_code)
            if r.ok:
                c.status = "CANCELLED"
                if self.cfg.queue_aware_supply:
                    # the refund is credited now; let this tick's planning use it
                    pen = self.est.p.cancel_penalty_pct / 100.0
                    self.w.balance += int(c.qty * c.offered * c.duration * (1 - pen))

    def _cancel_for_overflow(self, sid: int, excess: int) -> None:
        """Cancel the contract whose cancellation saves the most: discarded units avoided over its
        remaining life minus the cancellation penalty (and minus re-buying what was still needed)."""
        t = self.w.tick
        pen = self.est.p.cancel_penalty_pct / 100.0
        best, best_net = None, 0.0
        for c in self.w.live_contracts(sid):
            if c.status != "ACTIVE" or c.end_tick <= t + 2:
                continue
            left = c.end_tick - t                                   # deliveries still to come
            refund_ticks = max(0, c.duration - (t - (c.start_tick or t)))
            avoided = min(c.qty, excess) * c.offered * left
            penalty = pen * c.qty * c.offered * refund_ticks
            rebuy = max(0, c.qty - excess) * c.offered * left / max(2, self.duration_now() or 2)  # replacement's activation lag
            net = avoided - penalty - rebuy
            if net > best_net:
                best, best_net = c, net
        if best is None:
            return
        r = self.rest.delete(f"/contracts/{best.id}")
        self.jlog("cancel_overflow", contract=best.id, store=sid, qty=best.qty, excess=excess,
                  saving=round(best_net), status=r.status)
        if r.ok:
            best.status = "CANCELLED"
            self.overflow_streak[sid] = 0
