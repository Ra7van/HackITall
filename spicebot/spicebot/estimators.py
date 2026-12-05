"""Online estimation of hidden quantities:
  * dpc (demandPerCustomer) and R (reservation price) from our own sales
  * per-zone sales-weighted average price from our own rating changes
  * rival prices / service level from public ratings and public team revenue
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field

from .model import RuleParams, customers_split, jround, willing_units

log = logging.getLogger("est")


@dataclass
class SaleObs:
    tick: int
    store: int
    pools: list[int]          # pool per zone computed with the *assumed* dpc=1 -> customers per zone
    price: float
    sold: int
    bound: bool               # stock-limited (sold < willing possibly)


@dataclass
class RivalStoreEst:
    price: float | None = None
    fill: float = 1.0
    dark: bool = False
    last_tick: int = 0
    samples: int = 0


class Estimators:
    def __init__(self, params: RuleParams, world, cfg) -> None:
        self.p = params
        self.w = world
        self.cfg = cfg
        self.obs: list[SaleObs] = []
        self.dpc = cfg.assumed_dpc
        self.k = cfg.assumed_k
        self.calibrated = False
        self.zone_avg: dict[int, float] = {}
        self.zone_avg_tick: dict[int, int] = {}
        self.rival: dict[int, RivalStoreEst] = {}
        self.team_fill: dict[str, float] = {}
        self.my_sold: dict[int, dict[int, int]] = {}      # tick -> store -> sold
        self.my_willing: dict[int, dict[int, int]] = {}   # tick -> store -> willing (est.)

    # ------------------------------------------------------------ helpers
    @property
    def reservation(self) -> float:
        return self.k * self.w.avg_wholesale

    def customers_by_zone(self, sid: int, tick: int, ratings: dict[int, float] | None = None) -> list[tuple[int, int]]:
        """Customers our/any store gets per zone during shopping of `tick`."""
        ratings = ratings or self.w.ratings_at(tick)
        out = []
        for zid in sorted(self.w.stores[sid].zones):
            members = self.w.zone_owned_members(zid)
            if sid not in members:
                continue
            rs = [ratings.get(m, self.w.stores[m].rating) for m in members]
            cust = customers_split(self.w.zones[zid].pop, rs)
            out.append((zid, cust[members.index(sid)]))
        return out

    def willing_for(self, sid: int, price: float, tick: int, ratings: dict[int, float] | None = None) -> int:
        R = self.reservation
        return sum(willing_units(jround(c * self.dpc), price, R)
                   for _, c in self.customers_by_zone(sid, tick, ratings))

    # ------------------------------------------------------------ per tick update
    def update_after_tick(self, tick: int, delivered: dict[int, int]) -> None:
        """Call once per tick after tick/zone-stats/market/contracts for `tick` are in."""
        inv_now = self.w.inv_history.get(tick, {})
        inv_prev = self.w.inv_history.get(tick - 1, {})
        prices = self.w.price_history.get(tick, {})
        sold_map = {}
        for sid in self.w.my_store_ids():
            if sid not in inv_now:
                continue
            prev = inv_prev.get(sid, 0)
            sold = max(0, prev + delivered.get(sid, 0) - inv_now[sid])
            sold_map[sid] = sold
            price = prices.get(sid, self.w.my_prices.get(sid, 0))
            cz = self.customers_by_zone(sid, tick)
            if not cz or price >= self.cfg.freeze_price:
                continue
            bound = inv_now[sid] == 0
            self.obs.append(SaleObs(tick, sid, [c for _, c in cz], float(price), sold, bound))
        self.my_sold[tick] = sold_map
        self.obs = self.obs[-400:]
        # rating bounds are game settings: widen our model's bounds if the server shows ratings outside them
        seen = list((self.w.rating_history.get(tick) or {}).values())
        if seen:
            self.p.rmax = max(self.p.rmax, max(seen))
            self.p.rmin = min(self.p.rmin, min(seen))
        self._fit_demand()
        self._update_zone_avgs(tick, sold_map)
        self._update_rivals(tick)

    def _fit_demand(self) -> None:
        """sold ~= dpc*C - (dpc/R)*C*p  (linear in a=dpc, b=dpc/R), unbound observations only."""
        xs = [o for o in self.obs if not o.bound and o.sold > 0]
        if len(xs) < 3:
            return
        s_cc = s_cp = s_pp = s_cy = s_py = 0.0
        prices = set()
        for o in xs:
            C = float(sum(o.pools))
            x1, x2, y = C, -C * o.price, float(o.sold)
            s_cc += x1 * x1
            s_cp += x1 * x2
            s_pp += x2 * x2
            s_cy += x1 * y
            s_py += x2 * y
            prices.add(round(o.price))
        W = self.w.avg_wholesale
        det = s_cc * s_pp - s_cp * s_cp
        if len(prices) >= 2 and abs(det) > 1e-9:
            a = (s_cy * s_pp - s_cp * s_py) / det
            b = (s_cc * s_py - s_cp * s_cy) / det
            if a > 0.05 and b > 1e-6:
                R = a / b
                k = R / W if W > 0 else self.k
                if 1.0 <= k <= 12.0 and 0.1 <= a <= 10.0:
                    self.dpc = 0.7 * self.dpc + 0.3 * a if self.calibrated else a
                    self.k = 0.7 * self.k + 0.3 * k if self.calibrated else k
                    self.calibrated = True
                    return
        # single price: keep k, solve dpc
        num = sum(o.sold for o in xs)
        den = sum(sum(o.pools) * max(1e-6, 1.0 - o.price / self.reservation) for o in xs)
        if den > 0:
            a = num / den
            if 0.1 <= a <= 10.0:
                self.dpc = 0.8 * self.dpc + 0.2 * a

    def _update_zone_avgs(self, tick: int, sold_map: dict[int, int]) -> None:
        rp = self.w.rating_history.get(tick - 1)
        rn = self.w.rating_history.get(tick)
        if not rp or not rn:
            return
        price_map = self.w.price_history.get(tick, {})
        inv_now = self.w.inv_history.get(tick, {})
        for sid, sold in sold_map.items():
            if sold <= 0 or sid not in rp or sid not in rn:
                continue
            if inv_now.get(sid, 0) <= 0:
                continue   # stock-bound: willing demand (hence F) is uncertain
            r0, r1 = rp[sid], rn[sid]
            if r1 >= self.p.rmax - 1e-9 or r1 <= self.p.rmin + 1e-9:
                continue
            price = float(price_map.get(sid, 0))
            if price <= 0:
                continue
            willing = self.my_willing.get(tick, {}).get(sid) or self.willing_for(sid, price, tick)
            willing = max(willing, sold)
            F = self.p.fulfillment_delta(willing, sold)
            pr = (r1 - r0) - F
            zones = [z for z, _ in self.customers_by_zone(sid, tick)]
            x = pr / self.p.delta_scale
            if x >= 0.999:
                continue
            if abs(pr) < 1e-7:
                # either we were the only seller or avg == our price; ask rivals' revenue
                others_sold = any(self._team_revenue_delta(self.w.stores[m].owner, tick) > 0
                                  for z in zones for m in self.w.zone_owned_members(z) if m != sid)
                if not others_sold:
                    continue
            avg = price / (1.0 - x)
            for z in zones:
                old = self.zone_avg.get(z)
                self.zone_avg[z] = avg if old is None else 0.5 * old + 0.5 * avg
                self.zone_avg_tick[z] = tick

    def _team_revenue_delta(self, team: str | None, tick: int) -> int:
        if not team:
            return 0
        a = self.w.lb_history.get(tick, {}).get(team)
        b = self.w.lb_history.get(tick - 1, {}).get(team)
        if not a or not b:
            return 0
        return a.revenue - b.revenue

    def _update_rivals(self, tick: int) -> None:
        rp = self.w.rating_history.get(tick - 1)
        rn = self.w.rating_history.get(tick)
        if not rp or not rn:
            return
        mine = set(self.w.my_store_ids())
        relevant = set()
        for sid in mine:
            for z in self.w.stores[sid].zones:
                relevant.update(self.w.zone_owned_members(z))
        relevant -= mine
        fmax = self.p.max_fulfillment_bonus
        R = self.reservation
        # pass 1: price from rating with full service assumed
        for j in relevant:
            if j not in rp or j not in rn:
                continue
            est = self.rival.setdefault(j, RivalStoreEst())
            zs = [z for z in self.w.stores[j].zones if z in self.zone_avg]
            if not zs:
                continue
            avg = sum(self.zone_avg[z] for z in zs) / len(zs)
            dr = rn[j] - rp[j]
            clamped = rn[j] >= self.p.rmax - 1e-9 or rn[j] <= self.p.rmin + 1e-9
            if abs(dr) < 1e-9 and not clamped:
                est.dark = True
                continue
            est.dark = False
            if clamped:
                continue
            fill = self.team_fill.get(self.w.stores[j].owner or "", 1.0)
            F = fmax if fill >= 0.999 else self.p.fulfillment_delta(1000, int(1000 * fill))
            p = avg * (1.0 - (dr - F) / self.p.delta_scale)
            p = min(max(p, 0.0), R * 1.2)
            est.price = p if est.price is None else 0.6 * est.price + 0.4 * p
            est.last_tick = tick
            est.samples += 1
        # pass 2: team service level from public revenue
        by_team: dict[str, list[int]] = {}
        for j in relevant:
            team = self.w.stores[j].owner
            if team:
                by_team.setdefault(team, []).append(j)
        for team, sids in by_team.items():
            rev = self._team_revenue_delta(team, tick)
            all_sids = self.w.stores_of(team)
            expected = 0.0
            known = True
            for j in all_sids:
                e = self.rival.get(j)
                if e is None or e.price is None:
                    known = False
                    break
                expected += e.price * self.willing_for(j, e.price, tick)
            if known and expected > 1:
                fill = max(0.0, min(1.0, rev / expected))
                old = self.team_fill.get(team, 1.0)
                self.team_fill[team] = 0.6 * old + 0.4 * fill

    def rival_view(self, j: int) -> tuple[float, float, bool]:
        """(price, fill, dark) best guess for a rival store."""
        e = self.rival.get(j)
        R = self.reservation
        default_p = (R + self.w.c_min) / 2.0
        if e is None or e.price is None:
            zs = [z for z in self.w.stores[j].zones if z in self.zone_avg]
            p = sum(self.zone_avg[z] for z in zs) / len(zs) if zs else default_p
            return p, self.team_fill.get(self.w.stores[j].owner or "", 1.0), bool(e and e.dark)
        return e.price, self.team_fill.get(self.w.stores[j].owner or "", 1.0), e.dark
