"""Auction: store valuation (with zone-completion synergy), budgeting and synchronized sniping."""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass, field

from . import bidding
from .planner import best_target, expected_price_frac
from .timing import ClockSync, clamp_lead, k_for, now_ms
from .transport import RestClient

log = logging.getLogger("auction")


@dataclass
class RoundPlan:
    round_id: int
    store_id: int
    ends_at: float            # server epoch ms
    cap: int                  # max we accept to pay
    amount: int               # planned snipe amount
    reason: str = ""
    thread: threading.Thread | None = None
    done: bool = False
    margin_ms: float | None = None   # per-plan snipe margin (sorter mode); None = configured margin
    bid_sent: bool = False           # at least one bid request went out for this round
    d: float = 0.0                   # desperation when planned
    pred: int = 0                    # predicted best rival bid
    two_shot: bool = False
    bargain: bool = False
    v2: bool = False                 # amount_v2: the amount is set at the snipe from the visible high
    m: float = 0.0                   # ... as high * (1 + m)
    floor: int = 0                   # ... and at least this when nobody has bid yet


@dataclass
class AuctionMemory:
    clock_offsets: list[float] = field(default_factory=list)   # local_recv - server_start
    closes: list[dict] = field(default_factory=list)
    late_overbids: int = 0
    rounds_seen: int = 0


class AuctionEngine:
    def __init__(self, world, est, cfg, rest: RestClient, logger) -> None:
        self.w = world
        self.est = est
        self.cfg = cfg
        self.rest = rest
        self.jlog = logger
        self.mem = AuctionMemory()
        self.plans: dict[int, RoundPlan] = {}
        self.round_state: dict[int, dict] = {}     # latest event per round (shared with snipe threads)
        self.lock = threading.Lock()
        self.last_bid_attempt = 0.0                # local epoch ms
        self.won_rounds: set[int] = set()
        self.balances: dict[str, int] = {}
        self.participants: list[str] = []
        self.last_change_recv: dict[int, float] = {}
        self.memory_path: str | None = None
        self.rival_fracs: dict[str, list[float]] = {}   # observed bid / balance per rival team (persisted)
        self.round_balances: dict[int, dict[str, int]] = {}
        self.clock = ClockSync(drift_aware=bool(getattr(cfg, "clock_drift_v3", False)))
        self.snipes_missed = 0
        self.round_hist: dict[int, list[tuple[float, int, str | None]]] = {}   # (recv, high, leader) per round
        self.late_jumps: list[float] = []          # final / visible-at-snipe-time - 1 (persisted)
        self.big_prices: list[float] = []          # price / starting cash of top stores (persisted)
        self._big_prices_other: list[float] = []   # the other definition's list, kept as loaded
        self.price_hist: list[tuple[float, float]] = []       # (ppo percentile, price / cash) earlier games
        self.price_hist_game: list[tuple[float, float]] = []  # ... this game's auction
        self.lost_bids = 0            # rounds lost in a row in which we sent a bid (reset on a win)

    # ------------------------------------------------------------------ persistent memory
    def load_memory(self, path: str) -> None:
        import json
        import os
        self.memory_path = path
        if not os.path.exists(path):
            return
        try:
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
        except (OSError, ValueError):
            return
        self.rival_fracs = {k: list(v)[-60:] for k, v in (m.get("rival_fracs") or {}).items()}
        self.late_jumps = [float(x) for x in (m.get("late_jumps") or []) if isinstance(x, (int, float))][-200:]
        key, other = self._big_keys()
        self.big_prices = [float(x) for x in (m.get(key) or []) if isinstance(x, (int, float))][-50:]
        self._big_prices_other = [float(x) for x in (m.get(other) or []) if isinstance(x, (int, float))][-50:]
        self.price_hist = [(float(p[0]), float(p[1])) for p in (m.get("price_hist") or [])
                           if isinstance(p, (list, tuple)) and len(p) == 2
                           and all(isinstance(x, (int, float)) for x in p)][-200:]
        if self.cfg.learn_across_games:
            if self.cfg.clock_drift_v3 and isinstance(m.get("clock_slope"), (int, float)):
                self.clock.seed_slope(float(m["clock_slope"]))
            if m.get("snipe_margin_ms"):
                # learning only ever widens the margin; never go below the configured default
                self.cfg.snipe_margin_ms = max(self.cfg.snipe_margin_ms, float(m["snipe_margin_ms"]))
            if m.get("bid_aggressiveness"):
                self.cfg.bid_aggressiveness = float(m["bid_aggressiveness"])
        self.jlog("memory_loaded", path=path, teams=len(self.rival_fracs),
                  snipe_margin=self.cfg.snipe_margin_ms, aggr=self.cfg.bid_aggressiveness)

    def save_memory(self) -> None:
        import json
        import os
        if not self.memory_path:
            return
        os.makedirs(os.path.dirname(self.memory_path) or ".", exist_ok=True)
        tmp = self.memory_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            data = {"rival_fracs": self.rival_fracs, "snipe_margin_ms": self.cfg.snipe_margin_ms,
                    "bid_aggressiveness": self.cfg.bid_aggressiveness}
            if self.cfg.clock_drift_v3:
                data["clock_slope"] = round(self.clock.slope, 6)
            data.update(self._extra_memory())
            json.dump(data, f)
        os.replace(tmp, self.memory_path)

    def _observe_bid(self, rid: int, leader: str | None, amount: int) -> None:
        if not leader or leader == self.w.team_name or amount <= 0:
            return
        bal = self.round_balances.get(rid, {}).get(leader)
        if not bal:
            return
        fr = min(1.0, amount / bal)
        xs = self.rival_fracs.setdefault(leader, [])
        xs.append(round(fr, 4))
        del xs[:-60]

    def rival_cap_estimate(self, team: str, balance: int) -> int:
        xs = self.rival_fracs.get(team) or []
        if not self.cfg.rival_bid_model or len(xs) < self.cfg.rival_model_min_samples:
            return balance
        q = sorted(xs)[min(len(xs) - 1, int(0.9 * len(xs)))]
        return int(balance * min(1.0, q * self.cfg.rival_bid_safety))

    # ------------------------------------------------------------------ settings
    @property
    def s(self) -> dict:
        return self.w.auction_settings or {}

    def cap_stores(self) -> int:
        return int(self.s.get("maxStoresPerTeam", 2))

    def round_ms(self) -> float:
        return float(self.s.get("roundDurationSeconds", 10)) * 1000.0

    def cooldown_ms(self) -> float:
        return float(self.s.get("bidCooldownMs", 500))

    def server_offset(self) -> float:
        """local_ms - server_ms (includes one-way latency; the minimum sample is the best estimate)."""
        if self.cfg.clock_sync_v2:
            o = self.clock.offset(now_ms())
            if o is not None:
                return o
        xs = sorted(self.mem.clock_offsets[-30:])
        if not xs:
            return 0.0
        return xs[max(0, int(len(xs) * 0.1) - 0)]

    # ------------------------------------------------------------------ valuation
    def _weights(self, hypo_ours: set[int], current_store: int | None) -> dict[int, float]:
        me = self.w.team_name
        pending = self._pending_store_ids(current_store)
        slots = self._competing_slots()
        p_owned = min(1.0, slots / max(1, len(pending))) if pending else 1.0
        closed_unsold = {self.w.store_by_name.get(ev.get("storeName")) for ev in self.w.closed_rounds.values()
                         if ev.get("winOutcome") in ("NO_BIDS", "NO_WINNER") or not ev.get("currentLeader")}
        w: dict[int, float] = {}
        for sid, s in self.w.stores.items():
            if sid in hypo_ours or s.owner == me:
                w[sid] = 1.0
            elif s.owner:
                w[sid] = self.cfg.weak_rival_weight
                if self.cfg.weak_cash_weight < 1.0 and self.balances.get(s.owner, 10**9) < self.reserve_needed(1):
                    w[sid] = self.cfg.weak_cash_weight   # little cash left for supply => weaker competitor
            elif sid in closed_unsold:
                w[sid] = 0.0
            elif sid == current_store:
                w[sid] = 1.0
            elif sid in pending:
                w[sid] = p_owned
            else:
                w[sid] = 0.0
        return w

    def _value(self, ours: set[int], weights: dict[int, float]) -> float:
        if self.cfg.valuation_v2:
            return self._value_v2(ours, weights)
        total = 0.0
        for zid, z in self.w.zones.items():
            mine = [s for s in z.store_ids if s in ours]
            if not mine:
                continue
            den = sum(weights.get(s, 0.0) for s in z.store_ids) + self._hidden_weight(zid)
            if den <= 0:
                continue
            share = len(mine) / den
            monopoly = all(s in ours or weights.get(s, 0.0) <= 1e-9 for s in z.store_ids)
            factor = 1.0 if monopoly else self.cfg.competitive_margin_factor
            if not monopoly:
                # partially contested: interpolate on the residual rival weight
                rival_w = sum(weights.get(s, 0.0) for s in z.store_ids if s not in ours)
                factor = self.cfg.competitive_margin_factor + (1 - self.cfg.competitive_margin_factor) * max(0.0, 1 - rival_w)
            total += z.pop * min(1.0, share) * factor
        return total

    def _value_v2(self, ours: set[int], weights: dict[int, float]) -> float:
        """Customer-equivalents with (1) a share that leans toward the whole zone when we expect to win
        the rating race (share = (ours/total weight) ** share_exponent) and (2) each store capped by what its
        shelf can sell per tick (shelf / (demandPerCustomer x share of customers who buy at our price))."""
        per_store = {sid: 0.0 for sid in ours}
        beta = self.cfg.share_exponent
        for zid, z in self.w.zones.items():
            mine = [x for x in z.store_ids if x in ours]
            if not mine:
                continue
            den = sum(weights.get(x, 0.0) for x in z.store_ids) + self._hidden_weight(zid)
            if den <= 0:
                continue
            share = min(1.0, (len(mine) / den) ** beta)
            monopoly = all(x in ours or weights.get(x, 0.0) <= 1e-9 for x in z.store_ids)
            if monopoly:
                factor = 1.0
            else:
                rival_w = sum(weights.get(x, 0.0) for x in z.store_ids if x not in ours)
                cmf = self.cfg.competitive_margin_factor
                factor = cmf + (1 - cmf) * max(0.0, 1 - rival_w)
            for x in mine:
                per_store[x] += z.pop * share * factor / len(mine)
        if not self.cfg.shelf_cap_value:
            return sum(per_store.values())
        R = self.est.reservation
        u = self.w.c_min or 1
        buy_frac = max(0.05, (R - u) / (2 * R)) if R > 0 else 0.35
        total = 0.0
        for x, cust in per_store.items():
            shelf = self.w.stores[x].shelf or 0
            cap = shelf / (self.est.dpc * buy_frac) if shelf > 0 else cust
            total += min(cust, cap)
        return total

    def _hidden_weight(self, zid: int) -> float:
        """If some stores' zones are still unknown (older server API, first game on a map), assume each
        zone has the average number of members and count the missing ones as likely competitors."""
        cov = self.w.membership_coverage()
        if cov >= 0.999 or not self.w.zones:
            return 0.0
        known = [s for s in self.w.stores.values() if s.zones]
        per_store = (sum(len(s.zones) for s in known) / len(known)) if known else 1.2
        expected = len(self.w.stores) * per_store / len(self.w.zones)
        return max(0.0, expected - len(self.w.zones[zid].store_ids))

    def ppo(self, sid: int) -> float:
        """Population per outpost: sum over the store's zones of zone population / outposts in the zone."""
        total = 0.0
        for zid in self.w.stores[sid].zones:
            z = self.w.zones.get(zid)
            if z is not None and z.store_ids:
                total += z.pop / len(z.store_ids)
        return total

    def _ppo_capped(self, sid: int) -> float:
        """ppo limited by what the store's shelf can sell per tick (same cap as _value_v2)."""
        v = self.ppo(sid)
        if not self.cfg.shelf_cap_value:
            return v
        shelf = self.w.stores[sid].shelf or 0
        if shelf <= 0:
            return v
        R = self.est.reservation
        u = self.w.c_min or 1
        buy_frac = max(0.05, (R - u) / (2 * R)) if R > 0 else 0.35
        return min(v, shelf / (self.est.dpc * buy_frac))

    def marginal_values(self, current_store: int | None) -> dict[int, float]:
        """Marginal value (customer-equivalents) of each candidate store given our holdings."""
        me = self.w.team_name
        held = {sid for sid, s in self.w.stores.items() if s.owner == me}
        cap = self.cap_stores()
        cands = self._pending_store_ids(current_store) | ({current_store} if current_store else set())
        if self.cfg.value_ppo:
            return {i: self._ppo_capped(i) + (self._denial_bonus(i, held) if self.cfg.denial_weight > 0 else 0.0)
                    for i in cands}
        out: dict[int, float] = {}
        base_w = self._weights(held, current_store)
        base = self._value(held, base_w)
        for i in cands:
            wi = self._weights(held | {i}, current_store)
            vi = self._value(held | {i}, wi) - base
            bonus = 0.0
            if len(held) + 1 < cap:
                for j in cands:
                    if j == i:
                        continue
                    if not (set(self.w.stores[i].zones) & set(self.w.stores[j].zones)):
                        continue
                    wij = self._weights(held | {i, j}, current_store)
                    vij = self._value(held | {i, j}, wij) - base
                    wj = self._weights(held | {j}, current_store)
                    vj = self._value(held | {j}, wj) - base
                    syn = vij - vi - vj
                    if syn > 0:
                        bonus = max(bonus, self.cfg.pair_completion_prob * syn)
            if self.cfg.denial_weight > 0:
                bonus += self._denial_bonus(i, held)
            out[i] = vi + bonus
        return out

    def _denial_bonus(self, sid: int, held: set[int]) -> float:
        """Taking the last free store of a zone whose other stores all belong to ONE rival
        prevents that rival's monopoly (clasamentul e relativ)."""
        bonus = 0.0
        cmf = self.cfg.competitive_margin_factor
        for zid in self.w.stores[sid].zones:
            others = [x for x in self.w.zones[zid].store_ids if x != sid]
            owners = {self.w.stores[x].owner for x in others}
            if others and len(owners) == 1 and None not in owners and self.w.team_name not in owners:
                bonus += self.cfg.denial_weight * self.w.zones[zid].pop * (1 - cmf)
        return bonus

    # ------------------------------------------------------------------ counter-strategy helpers
    def _consensus_score(self, sid: int) -> float:
        """What a naive 'sort by shelf + population' bot thinks a store is worth. Scale-free: the weighted
        average of the store's percentile by shelf and by accessible population over all stores of the map."""
        cache = getattr(self, "_consensus_cache", None)
        if cache is None or cache[0] != len(self.w.stores):
            ids = list(self.w.stores)
            shelf = {k: float(self.w.stores[k].shelf or 0) for k in ids}
            pop = {k: float(sum(self.w.zones[z].pop for z in self.w.stores[k].zones if z in self.w.zones)) for k in ids}
            sv, pv = list(shelf.values()), list(pop.values())
            ws, wp = self.cfg.sorter_shelf_w, self.cfg.sorter_pop_w
            tot = (ws + wp) or 1.0
            score = {k: (ws * self._percentile(shelf[k], sv) + wp * self._percentile(pop[k], pv)) / tot for k in ids}
            cache = (len(self.w.stores), score)
            self._consensus_cache = cache
        return cache[1].get(sid, 0.5)

    @staticmethod
    def _percentile(value: float, pool: list[float]) -> float:
        if not pool:
            return 0.5
        below = sum(1 for x in pool if x < value)
        equal = sum(1 for x in pool if x == value)
        return (below + 0.5 * equal) / len(pool)

    def _predicted_rival_bid(self, must: bool) -> int:
        """Highest bid we expect from an eligible rival: its cash x its usual bid share."""
        me = self.w.team_name
        cap_s = self.cap_stores()
        best = 0
        for team, bal in self.balances.items():
            if team == me or len(self.w.stores_of(team)) >= cap_s:
                continue
            xs = self.rival_fracs.get(team) or []
            if must or len(xs) < self.cfg.rival_model_min_samples:
                frac = self.cfg.rival_prior_frac
            else:
                frac = sorted(xs)[min(len(xs) - 1, int(0.9 * len(xs)))]
            best = max(best, int(bal * min(1.0, frac * self.cfg.rival_bid_safety)))
        return best

    def _pending_store_ids(self, current_store: int | None) -> set[int]:
        closed = {self.w.store_by_name.get(ev.get("storeName")) for ev in self.w.closed_rounds.values()}
        return {sid for sid, s in self.w.stores.items()
                if not s.owner and sid not in closed and sid != current_store}

    def _competing_slots(self) -> int:
        cap = self.cap_stores()
        slots = 0
        for team in self.participants or list(self.balances):
            owned = len(self.w.stores_of(team))
            if owned < cap and self.balances.get(team, 1) > 0:
                slots += cap - owned
        return slots

    def refresh_balances(self) -> None:
        r = self.rest.get("/leaderboard", timeout=2.0)
        if r.ok and isinstance(r.data, list):
            self.balances = {e["teamName"]: int(e.get("balance", 0)) for e in r.data
                             if not e.get("classificationStatus") or e.get("classificationStatus") in (None, "", "NONE")}
            self.participants = list(self.balances)
            me = self.w.team_name
            if me in self.balances:
                self.w.balance = self.balances[me]

    # ------------------------------------------------------------------ decisions
    def reserve_needed(self, n_stores: int) -> int:
        est_demand = 0.0
        R = self.est.reservation
        u = self.w.c_min or 1
        p_star = (R + u) / 2
        # average store customer count on this map
        if self.w.zones and self.w.stores:
            avg_cust = sum(z.pop for z in self.w.zones.values()) / max(1, len(self.w.stores))
            est_demand = avg_cust * self.est.dpc * max(0.0, 1 - p_star / R) * 1.3
        b0 = int(self.s.get("startingBalance", 0)) or self.w.balance or 0
        if self.cfg.reserve_v2:
            # what one shortest useful contract costs at a realistic demand (the old formula assumed 1.3x the
            # demand of an average store and 10 ticks: ~35k of 100k held back in game 15, all of it then
            # spent by the opening anyway). The opening scales to the cash left; sales pay from tick ~2.
            est_demand /= 1.3
            per_store = max(int(self.cfg.reserve_min_frac * b0),
                            int(est_demand * u * self.cfg.reserve_boot_ticks_v2))
            return min(per_store * n_stores, int(self.cfg.reserve_max_frac_v2 * b0)) if b0 else per_store * n_stores
        per_store = max(int(self.cfg.reserve_min_frac * b0), int(est_demand * u * self.cfg.reserve_boot_ticks))
        # Cap: with expensive goods a fixed number of boot ticks can exceed the whole starting cash (seen on a
        # map with 3x prices: no bids at all). The opening scales its contracts to the cash left, so a share
        # of the starting cash is enough.
        return min(per_store * n_stores, int(self.cfg.reserve_max_frac * b0)) if b0 else per_store * n_stores

    def desperation(self, progress: float) -> float:
        held = len([x for x, s in self.w.stores.items() if s.owner == self.w.team_name])
        return bidding.desperation(held, self.cap_stores(), progress, self.lost_bids, self.cfg)

    def decide(self, ev: dict) -> RoundPlan | None:
        rid = int(ev["roundId"])
        sid = self.w.store_by_name.get(ev.get("storeName"))
        me = self.w.team_name
        if sid is None:
            log.warning("unknown store in auction: %s", ev.get("storeName"))
            return None
        held = [x for x, s in self.w.stores.items() if s.owner == me]
        need = self.cap_stores() - len(held)
        if need <= 0:
            return None
        if self.cfg.auction_mode == "sorter":
            return self._decide_sorter(ev, rid, sid, held, need)
        skip = self._friendly_skip(rid, sid)
        if skip:
            self.jlog("auction_skip", round=rid, store=sid, reason=skip)
            return None
        mv = self.marginal_values(sid)
        if self.cfg.multizone_priority > 0:
            # priority: own at least one store at the intersection of 2+ zones. While we have none, such stores
            # are worth (1 + priority) times more (higher cap, passes the patience rule); afterwards, normal values.
            have_multi = any(len(self.w.stores[x].zones) >= 2 for x in held)
            if not have_multi:
                for k in list(mv):
                    if len(self.w.stores[k].zones) >= 2:
                        mv[k] *= 1.0 + self.cfg.multizone_priority
        my_v = mv.get(sid, 0.0)
        others = sorted((v for k, v in mv.items() if k != sid), reverse=True)
        pending_after = len(others)
        slots = max(0, self._competing_slots() - need)          # rivals' slots
        scarcity = slots / max(1, pending_after)
        if others:
            q = 1.0 - min(0.9, 0.5 * scarcity)
            idx = min(len(others) - 1, max(0, int((1 - q) * len(others))))
            alt = others[idx]
        else:
            alt = 0.0
        must = pending_after < need or (pending_after <= need + 1 and scarcity >= 1.0)
        progress_now = len(self.w.closed_rounds) / max(1, len(self.w.stores))
        # never end the auction with zero stores: without one we cannot trade at all (DNQ)
        urgent_at = self.cfg.ab_urgent_after if self.cfg.adaptive_budget else self.cfg.urgent_after_progress
        urgent = not held and progress_now >= urgent_at
        must = must or urgent
        ratio = my_v / alt if alt > 1e-9 else 10.0
        balance = self.w.balance or int(self.s.get("startingBalance", 0))
        free = balance - self.reserve_needed(len(held) + need)
        if free <= 0:
            free = max(0, balance - self.reserve_needed(len(held) + 1)) if must else 0
        if free <= 0:
            self.jlog("auction_skip", round=rid, store=sid, reason="no_free_budget", balance=balance,
                      reserve=self.reserve_needed(len(held) + need))
            return None
        b0_slot = int(self.s.get("startingBalance", 0)) or balance
        # A and B only where zone membership is known (else the outpost is valued as average, as before)
        zones_known = self.w.membership_coverage() >= 0.999 and bool(self.w.stores[sid].zones)
        if zones_known and self._keep_slot_skip(sid, held, need, must, free, b0_slot):
            self.jlog("auction_skip", round=rid, store=sid, reason="keep_big_slot", free=free,
                      big_price=self.expected_big_price(b0_slot))
            return None
        in_plan, plan_price, partner_price = False, 0, 0
        if self.cfg.pair_planner and not must and zones_known:
            in_plan, plan_price, partner_price = self._pair_plan(sid, mv, need, free, b0_slot)
            if in_plan is None:
                in_plan = False      # nothing fits at the expected prices: normal rules
            elif not in_plan:
                self.jlog("auction_skip", round=rid, store=sid, reason="not_in_plan", free=free,
                          price_exp=plan_price, value=my_v)
                return None
        if my_v <= 0:
            if self.w.membership_coverage() < 0.999 or not self.w.stores[sid].zones:
                my_v = max(1e-6, alt) if alt > 0 else 1.0     # unknown store: treat as average, do not skip
                ratio = 1.0
            else:
                return None
        adaptive = self.cfg.adaptive_budget
        b0 = int(self.s.get("startingBalance", 0)) or balance
        # patience: early rounds (everyone still has full cash) demand a clearly better store
        total_rounds = max(1, len(self.w.stores))
        progress = len(self.w.closed_rounds) / total_rounds
        threshold = self.cfg.min_value_ratio_to_bid + self.cfg.patience_bonus * max(0.0, 1.0 - progress / 0.6)
        d = self.desperation(progress) if adaptive else 0.0
        q = self._percentile(my_v, list(mv.values()))
        if adaptive:
            threshold = bidding.skip_threshold(threshold, d)
        big_wait = bool(self.cfg.keep_big_slot and zones_known and need == 1 and held and self.is_big(sid)
                        and not any(self.is_big(x) for x in held))
        if not must and not in_plan and not big_wait and ratio < threshold:
            if self.cfg.bargain_bids and need >= self.cap_stores() and ratio >= self.cfg.bargain_min_ratio:
                return self._bargain_plan(ev, rid, sid, free, balance, need, progress, q, d, ratio, my_v, alt)
            self.jlog("auction_skip", round=rid, store=sid, value=my_v, alt=alt, ratio=ratio, threshold=threshold)
            return None
        top = 0
        if adaptive:
            share = bidding.adaptive_share(progress, need, q, d, self.cfg)
            cash_cap = int(free) if must else int(free * share)
            top = bidding.top_store_cap(q, balance, b0, len(held), need, self.cfg)
            cash_cap = max(cash_cap, top)
            cap = cash_cap
        else:
            share = None
            if need >= 2:
                share = self.cfg.first_store_budget_share + self.cfg.great_store_bonus_share * max(0.0, min(1.0, ratio - 1.0))
                cash_cap = int(free * min(0.85, share))
            else:
                cash_cap = int(free)
            big_rule = None
            if self.cfg.big_store_budget and need >= 1 and not must:
                big_rule = self._big_store_cap(sid, held, need, free, b0, cash_cap)
                if big_rule is not None:
                    cash_cap = big_rule[0]
            if big_rule is not None and big_rule[1] == "big":
                cap = cash_cap
            else:
                cap = cash_cap if must else int(cash_cap * max(0.3, min(1.0, ratio)))
            if cap <= 0:
                self.jlog("auction_skip", round=rid, store=sid, reason="keep_for_big", free=free,
                          keep=self.expected_big_price(b0))
                return None
        arb = 1.0
        big_now = bool(self.cfg.big_store_budget and self.is_big(sid))
        if self.cfg.arbitrage_strength > 0 and not must:
            # value arbitrage: pay more where the crowd under-rates the store, less where it over-rates it
            pool_ids = list(mv)
            v_pct = self._percentile(my_v, [mv[k] for k in pool_ids])
            c_pct = self._percentile(self._consensus_score(sid), [self._consensus_score(k) for k in pool_ids])
            arb = max(0.6, min(1.4, 1.0 + self.cfg.arbitrage_strength * (v_pct - c_pct)))
            if big_now:
                arb = max(1.0, arb)      # the crowd rates top stores highly; that is no reason to pay less
            ceiling = max(int(free), top) if free > 0 else cap
            cap = min(int(cap * arb), ceiling)
        if in_plan:
            want = int(plan_price * (1 + self.cfg.pp_price_margin))
            cap = min(int(self.cfg.big_share * free), max(cap, want))
            if partner_price:
                cap = min(cap, max(want, int(free) - partner_price))   # leave room for the other one of the pair
        if self.cfg.keep_big_slot and not must and zones_known and self.is_big(sid):
            cap = min(cap, int(self.cfg.big_share * free))             # spec: 85% of free cash, not 100%
        # never pay more than what any eligible rival can afford (+1)
        cap_s = self.cap_stores()
        rival_max = 0
        for team, bal in self.balances.items():
            if team == me:
                continue
            if len(self.w.stores_of(team)) < cap_s:
                rival_max = max(rival_max, bal if must else self.rival_cap_estimate(team, bal))
        cap = min(cap, rival_max + self.cfg.bid_increment)
        min_bid = int(self.s.get("minBid", 1))
        cap = max(cap, min_bid) if free > 0 or must else 0
        cap = min(cap, balance)
        if cap < min_bid:
            return None
        # with few competing buyers (low scarcity) bid lower; must-win rounds bid the full cap
        comp = 1.0 if must else min(1.0, 0.35 + scarcity)
        amount = max(min_bid, int(cap * self.cfg.bid_aggressiveness * comp))
        pred = None
        if self.cfg.smart_amount:
            # bid what is needed to beat the expected best rival bid, not a fixed share of our cap
            pred = self._predicted_rival_bid(must)
            if adaptive:
                amount = bidding.bid_amount(pred, cap, d, self.cfg.bid_increment, min_bid)
            else:
                amount = max(min_bid, min(cap, pred + self.cfg.bid_increment))
        two = bool(self.cfg.two_shot and (must or d >= self.cfg.two_shot_desp or q >= self.cfg.ab_top_quality))
        v2 = bool(self.cfg.amount_v2)
        m_amt, floor = 0.0, 0
        if v2:
            # the amount is decided at the snipe from the visible high; losing a store we need costs far more
            # than overpaying, so must-win and top stores get a wider markup and a floor for empty rounds
            m_amt = self.amount_margin()
            if must or q >= self.cfg.ab_top_quality:
                m_amt = min(self.cfg.amount_m_max, m_amt * self.cfg.amount_must_mult)
                floor = int(cap * self.cfg.amount_must_floor)
            amount = min_bid
        plan = RoundPlan(round_id=rid, store_id=sid, ends_at=float(ev["endsAtEpochMs"]), cap=cap, amount=amount,
                         reason=f"v={my_v:.0f} alt={alt:.0f} ratio={ratio:.2f} need={need} must={must} scar={scarcity:.2f}",
                         d=d, pred=int(pred or 0), two_shot=two, v2=v2, m=m_amt, floor=floor)
        self.jlog("auction_plan", round=rid, store=sid, cap=cap, amount=amount, value=my_v, alt=alt, arb=round(arb, 3),
                  pred_rival=pred,
                  ratio=ratio, need=need, must=must, scarcity=scarcity, rival_max=rival_max, free=free,
                  progress=round(progress, 3), q=round(q, 3), d=round(d, 3),
                  share=round(share, 3) if share is not None else None, top=top, lost_bids=self.lost_bids,
                  two_shot=two, v2=v2, m=round(m_amt, 3), floor=floor)
        return plan

    def _friendly_skip(self, rid: int, sid: int) -> str | None:
        """Practice games with several of our bots: split the rounds among the friends that still need stores
        and never enter a zone a friend already serves. Never applied when we would otherwise end empty."""
        names = [n for n in (self.cfg.friendly_teams or []) if n and n != self.w.team_name]
        if not names:
            return None
        held = [x for x, s in self.w.stores.items() if s.owner == self.w.team_name]
        progress = len(self.w.closed_rounds) / max(1, len(self.w.stores))
        if not held and progress >= self.cfg.urgent_after_progress:
            return None
        cap_s = self.cap_stores()
        zones = set(self.w.stores[sid].zones)
        for n in names:
            if any(zones & set(self.w.stores[x].zones) for x in self.w.stores_of(n)):
                return "friend_zone"
        group = sorted([self.w.team_name] + [n for n in names if n in self.balances
                                             and len(self.w.stores_of(n)) < cap_s])
        if len(group) > 1 and rid % len(group) != group.index(self.w.team_name):
            return "friend_round"
        return None

    def _big_store_cap(self, sid: int, held: list[int], need: int, free: int, b0: int,
                       cash_cap: int) -> tuple[int, str] | None:
        """One big + one cheap: winners of the practice games all had one top store (2 zones, ~2x the revenue
        of ours). While we hold no top store and some are still to come, a cheap store may not eat the money
        a top store will cost; a top store may take most of the free cash (the second, cheap store is
        bought with what is left, and the zero-store/must rules still guarantee one)."""
        have_big = any(self.is_big(x) for x in held)
        if have_big:
            return None
        if self.is_big(sid):
            return max(cash_cap, int(free * self.cfg.big_share)), "big"
        if need < 2:
            return None          # holding one store already: never risk ending with a single store
        big_left = [x for x in self._pending_store_ids(sid) if self.is_big(x)]
        if not big_left:
            return None
        keep = self.expected_big_price(b0)
        if keep > free * self.cfg.big_share:
            return None          # a top store is out of reach at the going price: do not starve for it
        return min(cash_cap, max(0, free - keep)), "keep"

    def _bargain_plan(self, ev, rid, sid, free, balance, need, progress, q, d, ratio, my_v, alt) -> RoundPlan | None:
        """A store our patience skips can still be worth it if it goes cheap: bid high + 1 at the deadline,
        up to a small cap. Only while we hold no store, so a slot stays free for a good one."""
        if self.cfg.adaptive_budget:
            base = free * bidding.adaptive_share(progress, need, q, d, self.cfg)
        else:
            base = free * min(0.85, self.cfg.first_store_budget_share)
        cap = int(base * self.cfg.bargain_frac * min(1.0, ratio))
        cap = min(cap, balance)
        min_bid = int(self.s.get("minBid", 1))
        if cap < min_bid:
            return None
        plan = RoundPlan(round_id=rid, store_id=sid, ends_at=float(ev["endsAtEpochMs"]), cap=cap, amount=min_bid,
                         reason=f"bargain v={my_v:.0f} alt={alt:.0f} ratio={ratio:.2f}", d=d, bargain=True)
        self.jlog("auction_plan", round=rid, store=sid, cap=cap, amount=min_bid, value=my_v, alt=alt, ratio=ratio,
                  need=need, must=False, bargain=True, progress=round(progress, 3), q=round(q, 3), free=free)
        return plan

    def _decide_sorter(self, ev: dict, rid: int, sid: int, held: list[int], need: int) -> RoundPlan | None:
        """Naive-but-common rival behaviour: rank the remaining stores by shelf + population, bid a fixed
        share of cash on the top ones, at the last moment."""
        cands = self._pending_store_ids(sid) | {sid}
        ranked = sorted(cands, key=lambda k: -self._consensus_score(k))
        rank = ranked.index(sid)
        must = len(cands) - 1 < need
        if not must and rank >= max(1, int(round(need * self.cfg.sorter_top_mult))):
            return None
        balance = self.w.balance or int(self.s.get("startingBalance", 0))
        spendable = max(0, balance - int(0.5 * self.reserve_needed(len(held) + need)))
        frac = self.cfg.sorter_frac_first if need >= 2 else self.cfg.sorter_frac_second
        amount = min(balance, max(int(self.s.get("minBid", 1)), int(spendable * frac)))
        if amount <= int(ev.get("currentHighBid") or 0):
            return None
        plan = RoundPlan(round_id=rid, store_id=sid, ends_at=float(ev["endsAtEpochMs"]), cap=amount, amount=amount,
                         reason=f"sorter rank={rank}", margin_ms=self.cfg.sorter_offset_ms)
        self.jlog("auction_plan", round=rid, store=sid, cap=amount, amount=amount, mode="sorter", rank=rank,
                  need=need, must=must, free=spendable)
        return plan

    # ------------------------------------------------------------------ events
    def on_auction_event(self, ev: dict, recv_ms: float) -> None:
        rid = int(ev["roundId"])
        status = ev.get("status")
        prev = self.round_state.get(rid)
        sid_ev = self.w.store_by_name.get(ev.get("storeName"))
        if sid_ev is not None and ev.get("zoneNames"):
            self.w.learn_store_zones(sid_ev, ev.get("zoneNames"))
        with self.lock:
            self.round_state[rid] = ev
        if status == "OPEN":
            self.round_hist.setdefault(rid, []).append((recv_ms, int(ev.get("currentHighBid") or 0),
                                                        ev.get("currentLeader")))
            self.w.open_rounds[rid] = ev
            if prev is None:
                self.mem.rounds_seen += 1
                if not ev.get("currentLeader") and int(ev.get("currentHighBid") or 0) == 0:
                    start = float(ev["endsAtEpochMs"]) - self.round_ms()
                    off = recv_ms - start
                    if -60_000 < off < 60_000:
                        self.mem.clock_offsets.append(off)
                        self.clock.add(recv_ms, start)
                self.refresh_balances()
                self.round_balances[rid] = dict(self.balances)
                self._observe_bid(rid, ev.get("currentLeader"), int(ev.get("currentHighBid") or 0))
                plan = self.decide(ev)
                if plan:
                    self.plans[rid] = plan
                    plan.thread = threading.Thread(target=self._snipe, args=(plan,), daemon=True, name=f"snipe-{rid}")
                    plan.thread.start()
            elif prev and prev.get("currentHighBid") != ev.get("currentHighBid"):
                self.last_change_recv[rid] = recv_ms
                self._observe_bid(rid, ev.get("currentLeader"), int(ev.get("currentHighBid") or 0))
        elif status == "CLOSED":
            self.w.open_rounds.pop(rid, None)
            self.w.closed_rounds[rid] = ev
            # detect last-moment overbids (sniping culture)
            ends = float(ev.get("endsAtEpochMs") or 0)
            lc = self.last_change_recv.get(rid)
            late_window = max(700.0, 3.0 * float(self.s.get("pollIntervalMs", 250)))
            if lc and ends and (lc - self.server_offset()) > ends - late_window:
                self.mem.late_overbids += 1
                self.cfg.bid_aggressiveness = min(1.0, self.cfg.bid_aggressiveness + 0.05)
            self.mem.closes.append({"round": rid, "store": ev.get("storeName"), "price": ev.get("currentHighBid"),
                                    "winner": ev.get("currentLeader"), "outcome": ev.get("winOutcome")})
            self._observe_bid(rid, ev.get("currentLeader"), int(ev.get("currentHighBid") or 0))
            self._record_jump(rid, ev)
            try:
                self._record_big_price(ev)
            except (KeyError, AttributeError):
                pass
            try:
                self._record_price(ev)
            except (KeyError, AttributeError):
                pass
            plan = self.plans.get(rid)
            if plan:
                plan.done = True
            if ev.get("currentLeader") == self.w.team_name:
                self.lost_bids = 0
            elif plan and plan.bid_sent:
                self.lost_bids += 1
            try:
                self.save_memory()
            except OSError as e:
                log.warning("memory save failed: %s", e)
            self.jlog("auction_closed", round=rid, store=ev.get("storeName"), price=ev.get("currentHighBid"),
                      winner=ev.get("currentLeader"), outcome=ev.get("winOutcome"))

    # ------------------------------------------------------------------ sniping
    def server_now(self) -> float:
        return now_ms() - self.server_offset()

    def _send_lead_ms(self, plan: RoundPlan) -> float:
        """How long before the server deadline the snipe request leaves."""
        margin = plan.margin_ms if plan.margin_ms is not None else self.cfg.snipe_margin_ms
        base = self.rest.rtt_quantile(0.95, 60.0) + margin
        dr = getattr(self.rest, "deadline_rtt", None)
        if self.cfg.adaptive_margin and plan.margin_ms is None and dr is not None:
            lead = dr.lead_ms(k_for(plan.d, self.cfg))
            if lead is not None:
                if dr.samples == 0:
                    # only pings so far: a GET is faster than a bid under load, so never lead less than
                    # the fixed formula until real bid round trips have been measured
                    lead = max(lead, base)
                return clamp_lead(lead, float(self.s.get("pollIntervalMs", 250)), self.cfg)
        return base

    def in_quiet_window(self, server_ms: float | None = None) -> bool:
        """True in the last moments of an open round, when we keep the network free for our bid."""
        now = self.server_now() if server_ms is None else server_ms
        win = max(1000.0, 4.0 * float(self.s.get("pollIntervalMs", 250)))
        for ev in list(self.w.open_rounds.values()):
            ends = float(ev.get("endsAtEpochMs") or 0)
            if ends and 0 <= ends - now <= win:
                return True
        return False

    def _sleep_until(self, local_ms: float) -> None:
        while True:
            d = local_ms - now_ms()
            if d <= 0:
                return
            if d > 30:
                time.sleep((d - 20) / 1000.0)
            else:
                time.sleep(0.001)

    def _sleep_until_server(self, server_ms: float) -> None:
        """Sleep until the given server time; the offset is re-read while waiting (clock drift)."""
        while True:
            now = now_ms()
            d = server_ms + self.server_offset() - now
            if self.cfg.clock_drift_v3 and self.cfg.clock_sync_v2:
                d -= self.clock.uncertainty(now)
            if d <= 0:
                return
            if d > 30:
                time.sleep(min(d - 20, 250.0) / 1000.0)
            else:
                time.sleep(0.001)

    def _attempt(self, plan: RoundPlan, amount: int, learn: bool = True, lead: float | None = None,
                 seen: dict | None = None):
        """seen: the round state the bid was computed from; its high bid and leader go into the log so the
        overpay of a win (price minus the best rival bid visible when we bid) can be measured afterwards."""
        seen = seen or {}
        cd = self.cooldown_ms()
        if now_ms() - self.last_bid_attempt < cd:
            self._sleep_until(self.last_bid_attempt + cd + 2)
        self.last_bid_attempt = now_ms()
        plan.bid_sent = True
        r = self.rest.bid(plan.round_id, amount, timeout=1.5)
        dr = getattr(self.rest, "deadline_rtt", None)
        if dr is not None and r.status != 0:
            # an early shot is a real bid round trip too; only a deadline shot can teach "too late"
            dr.on_bid(r.rtt_ms, expired=learn and r.error_code == "ROUND_EXPIRED")
        extra = {}
        if dr is not None and dr.srtt is not None:
            extra = dict(srtt=round(dr.srtt, 1), rttvar=round(dr.rttvar, 1), reserve=round(dr.reserve, 1))
        self.jlog("bid", round=plan.round_id, amount=amount, status=r.status, code=r.error_code, msg=r.message[:160],
                  rtt=round(r.rtt_ms, 1), lead_ms=round(lead, 1) if lead is not None else None,
                  left_ms=round(plan.ends_at - self.server_now(), 1), first_shot=not learn,
                  high_seen=int(seen.get("currentHighBid") or 0), leader_seen=seen.get("currentLeader"),
                  cap=plan.cap, m=round(plan.m, 3) if plan.v2 else None, **extra)
        return r

    def _on_snipe_missed(self, plan: RoundPlan, lead: float) -> None:
        """We woke up for the snipe after the round had closed: say so (it used to be silent) and widen the
        send lead, as for an expired bid."""
        self.snipes_missed += 1
        dr = getattr(self.rest, "deadline_rtt", None)
        if self.cfg.clock_drift_v3 and dr is not None:
            dr.on_bid(0.0, expired=True)
        self.jlog("snipe_missed", round=plan.round_id, cap=plan.cap, amount=plan.amount, lead_ms=round(lead, 1),
                  late_ms=round(self.server_now() - plan.ends_at, 1), slope=round(self.clock.slope, 5),
                  resets=self.clock.resets, reserve=round(dr.reserve, 1) if dr is not None else None)

    def _extra_memory(self) -> dict:
        return {"late_jumps": [round(x, 4) for x in self.late_jumps[-200:]],
                self._big_keys()[0]: [round(x, 4) for x in self.big_prices[-50:]],
                self._big_keys()[1]: [round(x, 4) for x in self._big_prices_other[-50:]],
                "price_hist": [[round(a, 4), round(b, 4)] for a, b in (self.price_hist + self.price_hist_game)[-200:]]}

    # ------------------------------------------------------------------ big-store budget
    def is_big(self, sid: int) -> bool:
        """A top store: serves 2+ zones (the spec: keep money for a 2-zone outpost), or ranks high by what the crowd
        looks at (shelf + reachable population percentile on this map).
        Strategies A/B: 2+ zones only; on a map without any, the top big_ppo_top share by population per outpost."""
        if self._big_v2():
            pool = [self.ppo(x) for x in self.w.stores]
            pct = {x: self._percentile(v, pool) for x, v in zip(self.w.stores, pool)}
            # a 2-zone outpost in two crowded zones can be worth less than an average one: it must also be
            # at least as valuable as the median outpost of the map
            qualified = {x for x, s in self.w.stores.items() if len(s.zones) >= 2 and pct[x] >= 0.5}
            if qualified:
                return sid in qualified
            return pct.get(sid, 0.0) >= 1.0 - self.cfg.big_ppo_top
        return len(self.w.stores[sid].zones) >= 2 or self._consensus_score(sid) >= self.cfg.big_q

    def _big_keys(self) -> tuple[str, str]:
        """Memory keys for top-store prices: (this config's definition, the other one). A and B call a store big
        by zones + value, the old rule also by crowd score, so their price lists must not mix."""
        return ("big_prices_v2", "big_prices") if self._big_v2() else ("big_prices", "big_prices_v2")

    def _big_v2(self) -> bool:
        return bool(self.cfg.keep_big_slot or self.cfg.pair_planner)

    def _keep_slot_skip(self, sid: int, held: list[int], need: int, must: bool, free: int, b0: int) -> bool:
        """Strategy A: the last free slot waits for a 2-zone outpost while one we can afford is still ahead."""
        if not self.cfg.keep_big_slot or must or need != 1 or not held:
            return False             # not held: a single-slot server, never hold the only slot
        if self.is_big(sid) or any(self.is_big(x) for x in held):
            return False
        if not any(self.is_big(x) for x in self._pending_store_ids(sid)):
            return False
        return self.expected_big_price(b0) <= self.cfg.big_share * free

    def expected_big_price(self, b0: int) -> int:
        xs = sorted(self.big_prices)
        frac = xs[len(xs) // 2] if len(xs) >= 2 else self.cfg.big_price_prior
        return int(frac * b0)

    # ------------------------------------------------------------------ strategy B: pair planner
    def _ppo_pct(self, sid: int) -> float:
        return self._percentile(self.ppo(sid), [self.ppo(x) for x in self.w.stores])

    def _record_price(self, ev: dict) -> None:
        sid = self.w.store_by_name.get(ev.get("storeName"))
        price = int(ev.get("currentHighBid") or 0)
        b0 = int(self.s.get("startingBalance", 0))
        if sid is None or b0 <= 0 or price <= 0 or not ev.get("currentLeader"):
            return
        self.price_hist_game.append((round(self._ppo_pct(sid), 4), round(price / b0, 4)))

    def _expected_price(self, sid: int, b0: int) -> int:
        """This auction's closed rounds first, then earlier games, then the priors (top store / ordinary)."""
        pct = self._ppo_pct(sid)
        if self.is_big(sid):
            prior = self.expected_big_price(b0) / b0
        else:
            prior = self.cfg.pp_prior_small * (0.5 + pct)      # ordinary: 0.5x .. 1.5x by value on the map
        k, win = self.cfg.pp_k, self.cfg.pp_window
        prior = expected_price_frac(pct, self.price_hist, prior, k, win)
        return int(expected_price_frac(pct, self.price_hist_game, prior, k, win) * b0)

    def _pair_plan(self, sid: int, mv: dict[int, float], need: int, free: int,
                   b0: int) -> tuple[bool | None, int, int]:
        """Is the current store in the most valuable set of outposts still ahead that we can afford?
        Returns (in plan, its expected price, expected price of its partner in the pair or 0); in plan is None
        when nothing fits at the expected prices (no plan: the normal rules decide, so a late cheap store is not
        skipped). Ties go to the current store."""
        prices = {x: self._expected_price(x, b0) for x in mv}
        cands = {x: (v * (1 + 1e-9) if x == sid else v, prices[x]) for x, v in mv.items()}
        target = best_target(cands, int(free), min(2, need), self.cfg.big_share)
        if not target:
            return None, prices.get(sid, 0), 0
        partner = sum(prices[x] for x in target if x != sid) if sid in target else 0
        return sid in target, prices.get(sid, 0), partner

    def _record_big_price(self, ev: dict) -> None:
        sid = self.w.store_by_name.get(ev.get("storeName"))
        price = int(ev.get("currentHighBid") or 0)
        b0 = int(self.s.get("startingBalance", 0))
        if sid is None or b0 <= 0 or price <= 0 or not ev.get("currentLeader") or not self.is_big(sid):
            return
        self.big_prices.append(price / b0)
        del self.big_prices[:-50]

    # ------------------------------------------------------------------ amount v2
    def seen_window_ms(self) -> float:
        """Bids placed this close to the deadline are invisible when our snipe leaves: the server broadcasts
        bid changes once per poll, and the snipe leaves a little before the end."""
        return float(self.s.get("pollIntervalMs", 250)) + self.cfg.snipe_min_lead_ms

    def amount_margin(self) -> float:
        """Markup over the visible high: the amount_q quantile of how much later bids raised the visible high
        (0 when nobody did), learned on this server; a prior until there are enough rounds."""
        xs = sorted(self.late_jumps)
        if len(xs) < self.cfg.amount_min_obs:
            m = self.cfg.amount_m_prior
        else:
            m = xs[min(len(xs) - 1, int(self.cfg.amount_q * (len(xs) - 1)))]
        return max(self.cfg.amount_m_min, min(self.cfg.amount_m_max, m))

    def _record_jump(self, rid: int, ev: dict) -> None:
        final = int(ev.get("currentHighBid") or 0)
        winner = ev.get("currentLeader")
        hist = self.round_hist.pop(rid, [])
        if final <= 0 or not winner or winner == self.w.team_name:
            return        # our own winning bid says nothing about rivals' late bids
        ends_local = float(ev.get("endsAtEpochMs") or 0) + self.server_offset()
        cut = ends_local - self.seen_window_ms()
        seen = max((h for t, h, who in hist if t <= cut and who != self.w.team_name), default=0)
        if seen > 0:
            self.late_jumps.append(max(0.0, final / seen - 1.0))
            del self.late_jumps[:-200]

    def snipe_amount(self, plan: RoundPlan, high: int) -> int:
        """amount_v2: beat the visible high by the learned late-bid markup (a sealed-bid against the bids we
        cannot see), never below high + increment, never above the cap."""
        inc = self.cfg.bid_increment
        if high > 0:
            x = max(high + inc, int(math.ceil(high * (1.0 + plan.m))))
        else:
            x = max(int(self.s.get("minBid", 1)), plan.floor)
        x = max(x, plan.amount)                 # plan.amount becomes the cap after a BID_TOO_LOW retry
        if x > plan.cap and high + inc <= plan.cap:
            x = plan.cap
        return x

    def _snipe(self, plan: RoundPlan) -> None:
        try:
            # keep the bid connection warm (cheap GETs, well before the deadline) and seed the estimator
            dr = getattr(self.rest, "deadline_rtt", None)
            ping = getattr(self.rest, "ping_bid", None)
            if (ping is not None and self.cfg.adaptive_margin and self.cfg.am_warm_pings > 0
                    and plan.ends_at - self.server_now() > 1500.0):
                for x in ping(int(self.cfg.am_warm_pings)):
                    if dr is not None:
                        dr.seed(x)
            lead = self._send_lead_ms(plan)
            inc = self.cfg.bid_increment
            if plan.two_shot:
                reserve = dr.reserve if dr is not None else 0.0
                first_srv = plan.ends_at - (self.cooldown_ms() + 2.0 * lead + reserve)
                if self.server_now() < first_srv - 20:
                    self._sleep_until_server(first_srv)
                    with self.lock:
                        st = self.round_state.get(plan.round_id, {})
                    if not plan.done and st.get("status") != "CLOSED" and st.get("currentLeader") != self.w.team_name:
                        high = int(st.get("currentHighBid") or 0)
                        amt = max(min(plan.cap, plan.pred + inc), high + inc)
                        if amt <= plan.cap:
                            self._attempt(plan, amt, learn=False, lead=lead, seen=st)
                lead = self._send_lead_ms(plan)
            self._sleep_until_server(plan.ends_at - lead)
            for attempt in range(3):
                with self.lock:
                    st = self.round_state.get(plan.round_id, {})
                if plan.done or st.get("status") == "CLOSED":
                    if attempt == 0:
                        self._on_snipe_missed(plan, lead)
                    return
                if st.get("currentLeader") == self.w.team_name:
                    return
                high = int(st.get("currentHighBid") or 0)
                amount = self.snipe_amount(plan, high) if plan.v2 else max(plan.amount, high + inc)
                if amount > plan.cap:
                    self.jlog("bid_skip_over_cap", round=plan.round_id, high=high, cap=plan.cap)
                    return
                r = self._attempt(plan, amount, lead=lead, seen=st)
                if r.ok:
                    return
                code = r.error_code or ""
                rtt = self.rest.rtt_quantile(0.95, 60.0)
                left = plan.ends_at - self.server_now()
                if code == "NETWORK":
                    # the request may never have reached the server: retry while there is time
                    if left > lead + self.cfg.snipe_min_lead_ms:
                        continue
                    return
                if code == "BID_TOO_LOW":
                    # parse the new high from the message
                    import re
                    m = re.search(r"high bid of (\d+)", r.message)
                    if m:
                        with self.lock:
                            st2 = dict(self.round_state.get(plan.round_id, {}))
                            st2["currentHighBid"] = int(m.group(1))
                            st2["currentLeader"] = st2.get("currentLeader") or "?"
                            self.round_state[plan.round_id] = st2
                    if left < self.cooldown_ms() + rtt + self.cfg.snipe_min_lead_ms:
                        return
                    plan.amount = plan.cap
                    continue
                if code == "BID_RATE_LIMITED":
                    wait = r.retry_after_ms or self.cooldown_ms()
                    if left < wait + rtt + self.cfg.snipe_min_lead_ms:
                        return
                    self.last_bid_attempt = now_ms() + wait - self.cooldown_ms()
                    continue
                if code == "ROUND_EXPIRED":
                    if not self.cfg.adaptive_margin:
                        self.cfg.snipe_margin_ms = min(600.0, self.cfg.snipe_margin_ms + 60.0)
                    return
                if code == "INSUFFICIENT_FUNDS":
                    if not self.in_quiet_window():
                        self.refresh_balances()
                    plan.cap = min(plan.cap, self.w.balance)
                    plan.amount = min(plan.amount, plan.cap)
                    if plan.amount <= high:
                        return
                    continue
                return
        except Exception as e:  # noqa: BLE001
            log.exception("snipe failed: %s", e)
