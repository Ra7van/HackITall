"""Rival bots modelled on the teams seen in practice game 12 (5 Dec 2026, "Game 4 - Standard 24", 12 teams,
none of them ours). Each style is a competent version of what that team did: same auction behaviour and
pricing idea, but with demand-sized supply (our world model), so they are not weakened by stockouts.

  escalator : (Andrei 1-3) bids from the round open and raises the high bid by ~40% every cooldown up to a
              big cap on high-population outposts; price starts at ~0.49 R and rises slowly with rating.
  climber   : (Diana 1-2, Wildcard 2) bids in the last ~1.5 s, +5% over the high bid each cooldown; prices
              low (~0.42 R) until its rating reaches the top, then raises it towards the static optimum.
  fixed     : (Yolooo 1) bids fixed steps of the starting cash (~6%, then +6% up to ~21%) a few seconds
              before the end; one fixed price (~0.45 R) all game.
  sniper    : (Moto 1-2) bids a small increment ~3 s before the end, then a last-moment snipe up to its cap;
              steady price (~0.56 R), rolling 20-tick contracts.
  valuer    : (ioan 1) one bid ~4.5 s before the end at its own valuation (or +5% over the high bid if that
              is still under its cap); steady price (~0.55 R).
  random    : wildcard: the auction style of one mode and the pricing style of another, both picked at random,
              every number shaken by +-40% (params {"seed": N} makes it repeatable).

Prices are fractions of R = k * average wholesale price (k assumed 3, as in every game so far) and bids are
fractions of the starting cash, so the bots scale with the map. Only the team's own key is used.

python tools/rivals.py --server URL --api-key KEY --mode escalator [--params '{"cap_frac": 0.9}']
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import random
import re
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from spicebot.config import BotConfig  # noqa: E402
from spicebot.estimators import Estimators  # noqa: E402
from spicebot.model import RuleParams  # noqa: E402
from spicebot.state import World  # noqa: E402
from spicebot.timing import now_ms  # noqa: E402
from spicebot.transport import RestClient, SseClient  # noqa: E402

COMMON = dict(k=3.0, dpc=1.5, demand_buffer=0.1, reserve_frac=0.15, max_overfill=0.6, lead=2)
MODES = {
    "escalator": dict(auction="escalate", open_frac=0.035, step=0.40, cap_frac=0.85, gamma=1.0, min_rank=0.35,
                      price="ramp", p0=0.49, p_slope=0.035, p_max=0.58, dur=50),
    "climber": dict(auction="late_pct", start_s=1.6, step=0.05, cap_frac=0.7, gamma=3.0, min_rank=1.0,
                    price="climb", p_low=0.42, r_hi=4.9, p_up_every=3, dur=50),
    "fixed": dict(auction="fixed_steps", start_s=5.0, fix_frac=0.06, fix_max=0.21, gamma=0.0, min_rank=1.0,
                  cap_frac=0.21, price="fixed", p_fixed=0.45, dur=50),
    "sniper": dict(auction="incr_snipe", start_s=3.0, inc_frac=0.008, final_ms=90.0, cap_frac=0.82, gamma=1.0,
                   min_rank=0.6, price="fixed", p_fixed=0.56, dur=20),
    "valuer": dict(auction="one_shot", start_s=4.5, step=0.05, cap_frac=0.45, gamma=1.5, min_rank=1.0,
                   price="fixed", p_fixed=0.55, dur=50),
}


PRICE_KEYS = ("price", "p0", "p_slope", "p_max", "p_low", "r_hi", "p_up_every", "p_fixed", "dur")


def random_params(rng: random.Random) -> tuple[str, str, dict]:
    """Wildcard rival: auction keys from one random mode, price keys from another, numbers jittered +-40%.
    Returns (auction mode, price mode, params)."""
    a_mode, p_mode = rng.choice(sorted(MODES)), rng.choice(sorted(MODES))
    out = {k: v for k, v in MODES[a_mode].items() if k not in PRICE_KEYS}
    out.update({k: v for k, v in MODES[p_mode].items() if k in PRICE_KEYS})
    for k, v in list(out.items()):
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v:
            out[k] = v * rng.uniform(0.6, 1.4)
    for k in ("p0", "p_max", "p_low", "p_fixed"):
        if k in out:
            out[k] = min(0.7, max(0.3, out[k]))
    if "p_max" in out and "p0" in out:
        out["p_max"] = max(out["p_max"], out["p0"])
    if "fix_max" in out:
        out["fix_max"] = max(out["fix_max"], out.get("fix_frac", 0.0))
    out["cap_frac"] = min(0.95, max(0.05, out["cap_frac"]))
    out["min_rank"] = min(1.0, out["min_rank"])
    out["dur"] = max(10, int(round(out["dur"])))
    if "p_up_every" in out:
        out["p_up_every"] = max(1, int(round(out["p_up_every"])))
    return a_mode, p_mode, out


def parse_limit(msg: str) -> int | None:
    m = re.search(r"limit of (\d+)", msg or "")
    return int(m.group(1)) if m else None


class Rival:
    def __init__(self, rest: RestClient, mode: str, params: dict) -> None:
        self.rest = rest
        self.mode = mode
        if mode == "random":
            params = dict(params)
            a_mode, p_mode, jit = random_params(random.Random(params.pop("seed", None)))
            self.P = {**COMMON, **jit, **params}
            print(f"random rival: auction like {a_mode}, prices like {p_mode}: {json.dumps(self.P)}", flush=True)
        else:
            self.P = {**COMMON, **MODES[mode], **params}
        self.w = World()
        self.cfg = BotConfig(assumed_k=self.P["k"], assumed_dpc=self.P["dpc"])
        self.est = Estimators(RuleParams(k=self.P["k"], dpc=self.P["dpc"]), self.w, self.cfg)
        self.lock = threading.Lock()
        self.rounds: dict[int, dict] = {}       # latest auction event per round
        self.threads: dict[int, threading.Thread] = {}
        self.offset = None                       # local_ms - server_ms (min over samples)
        self.last_bid = 0.0
        self.b0 = None
        self.max_dur = None
        self.prices: dict[int, int] = {}
        self.climb_t: dict[int, int] = {}
        self.won = 0
        self._sup_fresh = False

    # ------------------------------------------------------------------ helpers
    def setup(self) -> None:
        me = self.rest.get("/teams/me").data
        self.w.team_name = me["teamName"]
        self.w.load_world(self.rest)
        self.b0 = int(me.get("balance") or (self.w.auction_settings or {}).get("startingBalance") or 100000)

    def value(self, sid: int) -> float:
        s = self.w.stores[sid]
        return float(sum(self.w.zones[z].pop for z in s.zones if z in self.w.zones))

    def cap_for(self, sid: int, balance: int) -> int:
        P = self.P
        vals = sorted((self.value(s) for s in self.w.stores), reverse=True)
        if not vals or vals[0] <= 0:
            return 0
        v = self.value(sid)
        rank = vals.index(v) / max(1, len(vals) - 1)
        if rank > P["min_rank"]:
            return 0
        owned = len([s for s in self.w.stores.values() if s.owner == self.w.team_name])
        if owned >= 2:
            return 0
        rel = (v / vals[0]) ** P["gamma"] if P["gamma"] > 0 else 1.0
        cap = int(self.b0 * P["cap_frac"] * rel)
        # keep money for supplies; the last store may take everything above the reserve
        free = balance - int(P["reserve_frac"] * self.b0)
        if owned == 0:
            free = min(free, balance - int(P["reserve_frac"] * self.b0) - int(0.05 * self.b0))
        return max(0, min(cap, free))

    def server_now(self) -> float:
        return now_ms() - (self.offset or 0.0)

    def sleep_until_server(self, t_ms: float) -> None:
        while True:
            d = t_ms - self.server_now()
            if d <= 0:
                return
            time.sleep(min(d, 200.0) / 1000.0 if d > 20 else 0.001)

    def bid(self, rid: int, amount: int) -> None:
        cd = float((self.w.auction_settings or {}).get("bidCooldownMs", 500))
        wait = self.last_bid + cd + 5 - now_ms()
        if wait > 0:
            time.sleep(wait / 1000.0)
        self.last_bid = now_ms()
        r = self.rest.bid(rid, int(amount), timeout=2.0)
        if not r.ok and r.error_code not in ("BID_TOO_LOW", "ROUND_EXPIRED"):
            print(f"bid {rid} {amount}: {r.status} {r.error_code} {r.message[:80]}", flush=True)

    def state(self, rid: int) -> dict:
        with self.lock:
            return dict(self.rounds.get(rid, {}))

    # ------------------------------------------------------------------ auction
    def on_auction(self, ev: dict, recv: float) -> None:
        rid = int(ev["roundId"])
        with self.lock:
            self.rounds[rid] = ev
        if ev.get("status") == "CLOSED":
            if ev.get("currentLeader") == self.w.team_name:
                self.won += 1
            return
        if ev.get("status") != "OPEN":
            return
        dur = float((self.w.auction_settings or {}).get("roundDurationSeconds", 10)) * 1000.0
        if not ev.get("currentLeader"):
            o = recv - (float(ev["endsAtEpochMs"]) - dur)
            self.offset = o if self.offset is None else min(self.offset, o)
        if rid not in self.threads:
            th = threading.Thread(target=self._round, args=(rid,), daemon=True)
            self.threads[rid] = th
            th.start()

    def _sid(self, ev: dict) -> int | None:
        return self.w.store_by_name.get(ev.get("storeName"))

    def _round(self, rid: int) -> None:
        try:
            getattr(self, "_a_" + self.P["auction"])(rid)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _open(self, rid: int):
        st = self.state(rid)
        sid = self._sid(st)
        if sid is None or st.get("status") != "OPEN":
            return None, None, 0
        return st, sid, float(st["endsAtEpochMs"])

    def _balance(self) -> int:
        r = self.rest.get("/teams/me")
        return int(r.data.get("balance", 0)) if r.ok else 0

    def _a_escalate(self, rid: int) -> None:
        st, sid, ends = self._open(rid)
        if sid is None:
            return
        cap = self.cap_for(sid, self._balance())
        if cap <= 0:
            return
        P = self.P
        while self.server_now() < ends - 150:
            st = self.state(rid)
            if st.get("status") != "OPEN":
                return
            if st.get("currentLeader") != self.w.team_name:
                high = int(st.get("currentHighBid") or 0)
                amt = max(int(P["open_frac"] * self.b0), int(high * (1 + P["step"])), high + 1)
                if amt > cap:
                    amt = cap
                if amt <= high:
                    return
                self.bid(rid, amt)
            time.sleep(0.05)

    def _a_late_pct(self, rid: int) -> None:
        st, sid, ends = self._open(rid)
        if sid is None:
            return
        self.sleep_until_server(ends - self.P["start_s"] * 1000.0)
        cap = self.cap_for(sid, self._balance())
        while cap > 0 and self.server_now() < ends - 120:
            st = self.state(rid)
            if st.get("status") != "OPEN":
                return
            if st.get("currentLeader") != self.w.team_name:
                high = int(st.get("currentHighBid") or 0)
                amt = max(int(high * (1 + self.P["step"])), high + 1, int(0.02 * self.b0))
                amt = min(amt, cap)
                if amt <= high:
                    return
                self.bid(rid, amt)
            time.sleep(0.03)

    def _a_fixed_steps(self, rid: int) -> None:
        st, sid, ends = self._open(rid)
        if sid is None:
            return
        self.sleep_until_server(ends - self.P["start_s"] * 1000.0)
        cap = self.cap_for(sid, self._balance())
        step = int(self.P["fix_frac"] * self.b0)
        amt = step
        while cap > 0 and self.server_now() < ends - 300:
            st = self.state(rid)
            if st.get("status") != "OPEN":
                return
            if st.get("currentLeader") != self.w.team_name:
                high = int(st.get("currentHighBid") or 0)
                while amt <= high:
                    amt += step
                if amt > min(cap, int(self.P["fix_max"] * self.b0)):
                    return
                self.bid(rid, amt)
            time.sleep(0.05)

    def _a_incr_snipe(self, rid: int) -> None:
        st, sid, ends = self._open(rid)
        if sid is None:
            return
        self.sleep_until_server(ends - self.P["start_s"] * 1000.0)
        cap = self.cap_for(sid, self._balance())
        if cap <= 0:
            return
        inc = max(1, int(self.P["inc_frac"] * self.b0))
        st = self.state(rid)
        high = int(st.get("currentHighBid") or 0)
        if st.get("currentLeader") != self.w.team_name and high + inc <= cap:
            self.bid(rid, high + inc)
        rtt = self.rest.rtt_quantile(0.9, 40.0)
        self.sleep_until_server(ends - self.P["final_ms"] - rtt)
        st = self.state(rid)
        if st.get("status") != "OPEN" or st.get("currentLeader") == self.w.team_name:
            return
        high = int(st.get("currentHighBid") or 0)
        amt = min(cap, max(high + inc, int(high * 1.012)))
        if amt > high:
            self.bid(rid, amt)

    def _a_one_shot(self, rid: int) -> None:
        st, sid, ends = self._open(rid)
        if sid is None:
            return
        self.sleep_until_server(ends - self.P["start_s"] * 1000.0)
        cap = self.cap_for(sid, self._balance())
        st = self.state(rid)
        if cap <= 0 or st.get("currentLeader") == self.w.team_name:
            return
        high = int(st.get("currentHighBid") or 0)
        amt = max(int(0.6 * cap), int(high * (1 + self.P["step"])), high + 1)
        if amt <= cap:
            self.bid(rid, amt)

    # ------------------------------------------------------------------ playing
    def R(self) -> float:
        return self.P["k"] * self.w.avg_wholesale

    def price_for(self, sid: int, rating: float) -> int:
        P, R, c = self.P, self.R(), float(self.w.c_min or 1)
        lo = c * 1.15
        kind = P["price"]
        if kind == "ramp":
            p = R * min(P["p_max"], P["p0"] + P["p_slope"] * max(0.0, rating - 3.0))
        elif kind == "climb":
            cur = self.prices.get(sid, int(R * P["p_low"]))
            top = (R + c) / 2.0
            t = self.w.tick
            if rating < P["r_hi"]:
                p = max(R * P["p_low"], cur - 2) if rating < P["r_hi"] - 0.05 else cur
            elif t - self.climb_t.get(sid, -99) >= P["p_up_every"]:
                p = min(top, cur + 1)
                self.climb_t[sid] = t
            else:
                p = cur
        else:
            p = R * P["p_fixed"]
        return int(round(max(lo, p)))

    def probe_duration(self, sid: int) -> int:
        if self.max_dur:
            return self.max_dur
        sups = sorted(self.w.suppliers.values(), key=lambda s: s.price)
        r = self.rest.post("/contracts", {"supplierId": sups[0].id, "storeId": sid, "quantityPerTick": 1,
                                          "offeredPrice": sups[0].price, "durationTicks": 10**6})
        x = parse_limit(r.message) if not r.ok else None
        if r.ok and isinstance(r.data, dict) and r.data.get("contractId"):
            self.rest.delete(f"/contracts/{r.data['contractId']}")
        self.max_dur = x or 10
        return self.max_dur

    def inflow(self, sid: int, t: int) -> int:
        q = 0
        for c in self.w.contracts.values():
            if c.store_id != sid:
                continue
            start = c.start_tick if c.start_tick is not None else self.w.tick + 1
            if start <= t <= c.end_tick:
                q += c.qty
        return q

    def on_tick_done(self) -> None:
        w = self.w
        if w.phase != "PLAYING":
            return
        mine = sorted(sid for sid, s in w.stores.items() if s.owner == w.team_name)
        if not mine:
            return
        X = self.probe_duration(mine[0])
        end = 10 * X
        self._sup_fresh = False
        self.cancel_stuck()
        t = w.tick
        ratings = {sid: s.rating for sid, s in w.stores.items()}
        for sid in mine:
            mk = w.my_market.get(sid, {})
            rating = float(mk.get("rating", w.stores[sid].rating))
            p = self.price_for(sid, rating)
            if self.prices.get(sid) != p:
                r = self.rest.put(f"/stores/{sid}/pricing",
                                  {"productCategory": "PRODUCE", "qualityTier": "STANDARD", "price": p})
                if r.ok:
                    self.prices[sid] = p
                else:
                    print(f"t{t} price {sid} {p}: {r.status} {r.message[:100]}", flush=True)
            # supply: cover the forecast at t + lead with contracts of the mode's duration
            inv = int(mk.get("inv", 0))
            shelf = int(mk.get("shelf") or w.stores[sid].shelf or 10**6)
            need = int(self.est.willing_for(sid, p, t + 1, ratings) * (1 + self.P["demand_buffer"])) + 1
            need = min(need, shelf)
            t2 = t + self.P["lead"]
            gap = need - self.inflow(sid, t2)
            if inv > self.P["max_overfill"] * shelf or gap <= max(2, 0.05 * need) or t2 >= end:
                continue
            d = max(2, min(self.P["dur"], X, end - t))
            self._order(sid, gap, d, t, need, inv)

    def _order(self, sid: int, qty: int, d: int, t: int, need: int, inv: int) -> None:
        """Split the order over the cheapest suppliers that still have free capacity (a full supplier only
        queues the contract, prepaid, and it may never start)."""
        w = self.w
        if not self._sup_fresh:
            w.refresh_suppliers(self.rest)
            self._sup_fresh = True
        keep = self.P["reserve_frac"] * 0.2 * self.b0
        for sp in sorted(w.suppliers.values(), key=lambda s: s.price):
            if qty <= 0:
                return
            free = sp.capacity - sp.used
            q = min(qty, free)
            q = min(q, int(max(0, w.balance - keep) // max(1, sp.price * d)))
            if q <= 0:
                continue
            r = self.rest.post("/contracts", {"supplierId": sp.id, "storeId": sid, "quantityPerTick": q,
                                              "offeredPrice": sp.price, "durationTicks": d})
            if r.ok:
                w.balance -= sp.price * q * d
                sp.used += q
                qty -= q
                if os.environ.get("RIVAL_DEBUG"):
                    print(f"t{t} contract {sid} q={q} d={d} @{sp.price} need={need} inv={inv} bal={w.balance}",
                          flush=True)
                continue
            print(f"t{t} contract {sid} q={q} d={d}: {r.status} {r.message[:100]}", flush=True)
            lim = parse_limit(r.message)
            if lim:
                self.max_dur = lim
                return

    def cancel_stuck(self) -> None:
        """A contract still queued after two ticks will most likely never start: take the money back."""
        for c in list(self.w.contracts.values()):
            if c.start_tick is None and self.w.tick - c.first_seen_tick >= 2:
                self.rest.delete(f"/contracts/{c.id}")
                self.w.contracts.pop(c.id, None)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--mode", required=True, choices=sorted(MODES) + ["random"])
    ap.add_argument("--params", default="{}")
    a = ap.parse_args()
    rest = RestClient(a.server, a.api_key)
    bot = Rival(rest, a.mode, json.loads(a.params))
    bot.setup()
    q: "queue.Queue" = queue.Queue()
    SseClient(a.server, a.api_key, q).start()
    pending = None
    got = set()
    while True:
        try:
            name, data, recv = q.get(timeout=0.05)
        except queue.Empty:
            name = None
        try:
            if name == "auction":
                bot.on_auction(data, recv)
                if data.get("status") == "CLOSED":
                    r = rest.get("/game/state")
                    if r.ok:
                        bot.w.apply_game_state(r.data)
            elif name == "tick":
                prev = bot.w.phase
                bot.w.on_tick(data)
                if bot.w.phase == "PLAYING":
                    if prev != "PLAYING":
                        bot.w.load_world(rest)
                    pending, got = bot.w.tick, set()
                elif bot.w.phase == "LOBBY" and prev in ("FINISHED", "PLAYING"):
                    bot = Rival(rest, a.mode, json.loads(a.params))
                    bot.setup()
            elif name == "zone-stats":
                bot.w.on_zone_stats(data, bot.w.tick)
            elif name == "market":
                bot.w.on_market(data, bot.w.tick)
                got.add("m")
            elif name == "contracts":
                bot.w.on_contracts(data, bot.w.tick)
                got.add("c")
            if pending is not None and ({"m", "c"} <= got):
                pending = None
                bot.on_tick_done()
        except Exception:  # noqa: BLE001
            traceback.print_exc()


if __name__ == "__main__":
    main()
