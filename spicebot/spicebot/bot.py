"""Orchestrator: event loop, phase handling, per-tick decision pipeline, multi-game reset."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .auction import AuctionEngine
from .config import BotConfig
from .estimators import Estimators
from .model import RuleParams
from .pricing import PricingEngine
from .state import World
from .supply import SupplyPlanner
from .timing import DeadlineRtt
from .transport import RestClient, SseClient

log = logging.getLogger("bot")


class JsonlLogger:
    def __init__(self, path: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.f = open(path, "a", encoding="utf-8")
        self.lock = threading.Lock()
        self.tick = 0

    def __call__(self, kind: str, **kw) -> None:
        rec = {"t": round(time.time(), 3), "tick": self.tick, "kind": kind, **kw}
        with self.lock:
            self.f.write(json.dumps(rec, default=str) + "\n")
            self.f.flush()


class Bot:
    def __init__(self, server: str, api_key: str, cfg: BotConfig, log_dir: str = "logs", label: str = "",
                 record_raw: bool = False) -> None:
        self.server = server
        self.api_key = api_key
        self.cfg_template = cfg
        self.rest = RestClient(server, api_key)
        # the bid-request RTT is a property of the network path, so it is learned once and kept across games
        self.rest.deadline_rtt = DeadlineRtt(cfg.am_alpha, cfg.am_beta, cfg.am_reserve_ms, cfg.am_reserve_max_ms,
                                             cfg.am_reserve_decay_ms)
        self.events: "queue.Queue" = queue.Queue()
        self.sse = SseClient(server, api_key, self.events)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.jlog = JsonlLogger(os.path.join(log_dir, f"{label or api_key[:8]}_{stamp}.jsonl"))
        # optional raw copy of every stream event (for match recordings); never affects decisions
        self.raw_events = None
        if record_raw:
            self.raw_events = open(os.path.join(log_dir, f"{label or api_key[:8]}_{stamp}.events.jsonl"), "a",
                                   encoding="utf-8")
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.memory_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "memory")
        self.stop_flag = threading.Event()
        self._new_game()

    # ------------------------------------------------------------------ lifecycle
    def _new_game(self) -> None:
        team = getattr(self, "world", None).team_name if getattr(self, "world", None) else None
        self.cfg = BotConfig(**self.cfg_template.to_dict())
        self.world = World()
        self.world.team_name = team
        self.params = RuleParams(k=self.cfg.assumed_k, dpc=self.cfg.assumed_dpc)
        self.est = Estimators(self.params, self.world, self.cfg)
        self.auction = AuctionEngine(self.world, self.est, self.cfg, self.rest, self.jlog)
        if team:
            self.auction.load_memory(self._memory_path(team))
        self.supply = SupplyPlanner(self.world, self.est, self.cfg, self.rest, self.jlog)
        self.pricing = PricingEngine(self.world, self.est, self.cfg, self.params, self.supply, self.jlog)
        self.playing_started = False
        self.pending_tick: int | None = None
        self.pending_since = 0.0
        self.got_market = False
        self.got_contracts = False
        self.prev_contracts: list = []
        self.game_key = None
        self.finished_logged = False

    def _memory_path(self, team: str) -> str:
        from urllib.parse import urlparse
        host = urlparse(self.server).netloc.replace(":", "_") or "server"
        safe = "".join(c if c.isalnum() else "_" for c in team)
        return os.path.join(self.memory_dir, f"{host}__{safe}.json")

    def _membership_path(self) -> str:
        from urllib.parse import urlparse
        host = urlparse(self.server).netloc.replace(":", "_") or "server"
        return os.path.join(self.memory_dir, f"{host}__zones.json")

    def _save_membership(self) -> None:
        """Cache the full zone -> stores map (seen in zone-stats) per map, for servers without storeIds."""
        if self.world.membership_coverage() < 0.999:
            return
        key = f"{self.world.map_id}:{len(self.world.stores)}"
        path = self._membership_path()
        try:
            data = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
            if data.get(key) != self.world.membership_snapshot():
                data[key] = self.world.membership_snapshot()
                os.makedirs(self.memory_dir, exist_ok=True)
                json.dump(data, open(path, "w", encoding="utf-8"))
        except (OSError, ValueError) as e:
            log.warning("membership cache save failed: %s", e)

    def _load_membership(self) -> None:
        if self.world.membership_coverage() >= 0.999:
            return
        path = self._membership_path()
        key = f"{self.world.map_id}:{len(self.world.stores)}"
        try:
            data = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
        except (OSError, ValueError):
            data = {}
        if key in data:
            n = self.world.apply_membership(data[key])
            self.jlog("membership_cache", key=key, links=n, coverage=round(self.world.membership_coverage(), 3))
        else:
            self.jlog("membership_unknown", key=key, coverage=round(self.world.membership_coverage(), 3))

    def identify(self) -> None:
        while not self.stop_flag.is_set():
            r = self.rest.get("/teams/me")
            if r.ok and isinstance(r.data, dict):
                self.world.team_name = r.data["teamName"]
                if not self.auction.memory_path:
                    self.auction.load_memory(self._memory_path(self.world.team_name))
                self.world.balance = int(r.data.get("balance") or 0)
                log.info("identified as %s (balance %s)", self.world.team_name, self.world.balance)
                self.jlog("identified", team=self.world.team_name)
                return
            log.warning("identify failed %s %s; retrying", r.status, r.message)
            time.sleep(2)

    def run(self) -> None:
        self.identify()
        self.world.load_world(self.rest)
        self._load_membership()
        self.game_key = (self.world.game_name, self.world.map_id)
        self.jlog("world", phase=self.world.phase, stores=len(self.world.stores), zones=len(self.world.zones),
                  suppliers=len(self.world.suppliers), W=self.world.avg_wholesale, c_min=self.world.c_min,
                  settings=self.world.auction_settings)
        self.sse.start()
        last_poll = 0.0
        while not self.stop_flag.is_set():
            try:
                name, data, recv = self.events.get(timeout=0.05)
            except queue.Empty:
                name = None
            try:
                if name and self.raw_events is not None:
                    self._record_raw(name, data, recv)
                if name:
                    self._dispatch(name, data, recv)
                # decision trigger
                if self.pending_tick is not None:
                    waited = (time.time() - self.pending_since) * 1000
                    if (self.got_market and self.got_contracts) or waited > self.cfg.decision_timeout_ms:
                        self._on_tick_complete(self.pending_tick)
                        self.pending_tick = None
                # idle polling for phase changes / new games
                now = time.time()
                if now - last_poll > (2.0 if self.world.phase in ("LOBBY", "FINISHED", "UNKNOWN") else 10.0):
                    last_poll = now
                    self._poll_state()
            except Exception as e:  # noqa: BLE001 - never die
                log.exception("loop error: %s", e)
                self.jlog("error", where="loop", err=repr(e))

    # ------------------------------------------------------------------ events
    def _record_raw(self, name: str, data, recv: float) -> None:
        try:
            self.raw_events.write(json.dumps({"t": round(recv / 1000.0, 3), "event": name, "data": data},
                                             default=str) + "\n")
            self.raw_events.flush()
        except (OSError, ValueError) as e:
            log.warning("raw event log failed: %s", e)

    def _dispatch(self, name: str, data, recv: float) -> None:
        w = self.world
        if name == "__connected__":
            self.jlog("sse_connected", n=self.sse.connects)
            return
        if name == "__disconnected__":
            self.jlog("sse_disconnected")
            return
        if name == "heartbeat":
            return
        if name == "tick":
            prev_phase = w.phase
            w.on_tick(data)
            self.jlog.tick = w.tick
            if w.phase == "PLAYING":
                last = getattr(self, "_last_tick_recv", None)
                if last is not None and w.tick == getattr(self, "_last_tick_no", -1) + 1:
                    gap = recv - last
                    if 200 < gap < 120_000:
                        est = self.pricing.tick_ms_est
                        self.pricing.tick_ms_est = gap if est is None else 0.8 * est + 0.2 * gap
                self._last_tick_recv, self._last_tick_no = recv, w.tick
                self.pricing.rtt_ms_est = self.rest.rtt_quantile(0.9, 50.0)
                if not self.playing_started:
                    self._start_playing("tick_event")
                self.pending_tick = w.tick
                self.pending_since = time.time()
                self.got_market = self.got_contracts = False
                if w.tick >= 1:
                    self.jlog("tick", balance=w.balance,
                              lb={k: [v.score, v.balance, v.revenue] for k, v in w.leaderboard.items()})
            elif w.phase == "FINISHED" and not self.finished_logged and prev_phase in ("PLAYING", "AUCTION"):
                self.finished_logged = True
                self.jlog("finished", lb={k: [v.score, v.balance, v.revenue] for k, v in w.leaderboard.items()})
                log.info("FINISHED: %s", {k: v.score for k, v in w.leaderboard.items()})
            return
        if name == "zone-stats":
            w.on_zone_stats(data, w.tick)
            self._save_membership()
            return
        if name == "market":
            w.on_market(data, w.tick)
            self.got_market = True
            return
        if name == "contracts":
            self.prev_contracts = list(w.live_contracts())
            w.on_contracts(data, w.tick)
            self.got_contracts = True
            return
        if name == "auction":
            if w.phase not in ("AUCTION",):
                w.phase = "AUCTION"
            self.auction.on_auction_event(data, recv)
            if data.get("status") == "CLOSED":
                self._after_round_closed(data)
            return

    def _after_round_closed(self, ev: dict) -> None:
        w = self.world
        r = self.rest.get("/game/state")
        if r.ok and isinstance(r.data, dict):
            w.apply_game_state(r.data)
        sid = w.store_by_name.get(ev.get("storeName"))
        if sid is not None and w.stores[sid].owner == w.team_name and sid not in w.my_prices:
            self._set_price(sid, self.cfg.freeze_price)
        # all rounds closed => PLAYING has begun on the server
        if len(w.closed_rounds) >= len(w.stores) or (r.ok and r.data.get("phase") == "PLAYING"):
            w.phase = "PLAYING"
            if not self.playing_started:
                self._start_playing("last_round_closed")

    def _poll_state(self) -> None:
        if self.auction.in_quiet_window():
            return      # keep the connection pool and server quiet right before a deadline
        r = self.rest.get("/game/state", timeout=3.0)
        if not r.ok or not isinstance(r.data, dict):
            return
        key = (r.data.get("gameName"), r.data.get("mapId"))
        phase = r.data.get("phase")
        self._maybe_refresh_stream(phase, key)
        if (self.game_key and key != self.game_key and phase in ("LOBBY", "AUCTION")) or \
                (self.world.phase in ("FINISHED", "PLAYING") and phase == "LOBBY"):
            log.info("new game detected: %s -> %s", self.game_key, key)
            self.jlog("new_game", old=self.game_key, new=key)
            self._new_game()
            self.identify()
            self.world.load_world(self.rest)
            self._load_membership()
            self.game_key = key
            return
        self.game_key = key
        if phase == "LOBBY" and self.world.phase != "LOBBY":
            self.world.load_world(self.rest)
        self.world.phase = phase if phase else self.world.phase
        if phase == "PLAYING" and not self.playing_started:
            self.world.apply_game_state(r.data)
            self._start_playing("poll")

    def _maybe_refresh_stream(self, phase, key) -> None:
        """Renew the stream once per finished game, and in a lobby when the stream is old enough that the
        server's lifetime limit could end it during the coming auction."""
        if not self.cfg.sse_refresh or self.sse.connected_at is None:
            return
        done = getattr(self, "_sse_refreshed", set())
        self._sse_refreshed = done
        tag = None
        if phase == "FINISHED" and self.sse.age_s() > 30.0:
            tag = ("FINISHED", key)
        elif phase == "LOBBY" and self.sse.age_s() > self.cfg.sse_refresh_lobby_age_s:
            tag = ("LOBBY", key, int(self.sse.connected_at))
        if tag is None or tag in done:
            return
        done.add(tag)
        self.jlog("sse_refresh", phase=phase, age_s=round(self.sse.age_s(), 1))
        self.sse.refresh()

    # ------------------------------------------------------------------ playing
    def _set_price(self, sid: int, price: int) -> None:
        price = int(price)
        if self.world.my_prices.get(sid) == price:
            return
        sup = next(iter(self.world.suppliers.values()), None)
        cat, tier = (sup.product, sup.quality) if sup else ("PRODUCE", "STANDARD")
        r = self.rest.put(f"/stores/{sid}/pricing", {"productCategory": cat, "qualityTier": tier, "price": price})
        if r.ok:
            self.world.my_prices[sid] = price
        else:
            self.jlog("price_error", store=sid, price=price, status=r.status, code=r.error_code, msg=r.message[:120])

    def _start_playing(self, why: str) -> None:
        self.playing_started = True
        w = self.world
        t0 = time.time()
        if not w.my_store_ids():
            r = self.rest.get("/game/state")
            if r.ok:
                w.apply_game_state(r.data)
        w.refresh_suppliers(self.rest)
        if w.tick >= 2:
            # joined (or restarted) mid-game: an earlier run already did the opening. Keep the
            # prices in force, learn the contract limit and let the normal per-tick plan continue.
            mine = w.my_store_ids()
            for sid in mine:
                if not w.my_prices.get(sid):
                    self._set_price(sid, self.cfg.freeze_price)   # never sell for free
            if mine:
                self.supply.probe_duration(mine[0])
            self.supply.opened = True
            self.jlog("resume_midgame", why=why, tick=w.tick, stores=mine, prices=dict(w.my_prices),
                      balance=w.balance, max_duration=self.supply.max_duration)
            log.info("resumed mid-game at tick %s (%s); stores=%s", w.tick, why, mine)
            return
        for sid in w.my_store_ids():
            if w.my_prices.get(sid) != self.cfg.freeze_price:
                self._set_price(sid, self.cfg.freeze_price)
        target = {sid: int((self.est.reservation + w.c_min) / 2) for sid in w.my_store_ids()}
        self.supply.opening(target)
        self.jlog("opening", why=why, stores=w.my_store_ids(), ms=round((time.time() - t0) * 1000, 1),
                  pending=[p.__dict__ for p in self.supply.pending], balance=w.balance)
        log.info("opening done (%s) in %.0f ms; stores=%s", why, (time.time() - t0) * 1000, w.my_store_ids())

    def _on_tick_complete(self, tick: int) -> None:
        w = self.world
        if w.phase != "PLAYING":
            return
        t0 = time.time()
        # record price in force during this tick (set after tick-1)
        w.price_history[tick] = dict(w.my_prices)
        # delivered units this tick (contracts ACTIVE at the start of the tick)
        delivered = {}
        scheduled = {}
        inv_prev = w.inv_history.get(tick - 1, {})
        for sid in w.my_store_ids():
            shelf = w.stores[sid].shelf or 10**6
            delivered[sid] = self.supply.delivered_at(sid, tick, self.prev_contracts, inv_prev.get(sid, 0), shelf)
            scheduled[sid] = sum(c.qty for c in self.prev_contracts
                                 if c.store_id == sid and c.status == "ACTIVE" and c.end_tick >= tick)
        self.est.update_after_tick(tick, delivered)
        w.refresh_suppliers(self.rest)
        prices, forecasts = self.pricing.decide()
        for sid, p in prices.items():
            self._set_price(sid, p)
        self.supply.plan_tick(prices, forecasts)
        self.jlog("decision", ms=round((time.time() - t0) * 1000, 1), prices=prices, forecasts=forecasts,
                  inv={s: w.my_market.get(s, {}).get("inv") for s in w.my_store_ids()},
                  ratings={s: round(w.stores[s].rating, 4) for s in w.my_store_ids()},
                  sold=self.est.my_sold.get(tick), dpc=round(self.est.dpc, 3), k=round(self.est.k, 3),
                  zone_avg={k: round(v, 2) for k, v in self.est.zone_avg.items()},
                  balance=w.balance, live=len(w.live_contracts()), pending=len(self.supply.pending),
                  delivered=delivered, scheduled=scheduled, unit_cost=round(self.supply.unit_cost(), 2),
                  H=round(self.pricing.adaptive_h), budget=round(self.pricing.budget_ms()),
                  tick_ms=round(self.pricing.tick_ms_est or 0))
