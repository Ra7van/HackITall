"""World state: the map, live data and per-tick history. Single-threaded access (bot loop)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .transport import RestClient

log = logging.getLogger("state")


@dataclass
class StoreInfo:
    id: int
    name: str
    shelf: int = 0
    zones: list[int] = field(default_factory=list)
    rating: float = 3.0
    owner: str | None = None


@dataclass
class ZoneInfo:
    id: int
    name: str
    pop: int
    store_ids: list[int] = field(default_factory=list)


@dataclass
class SupplierInfo:
    id: int
    name: str
    price: int
    capacity: int
    used: int
    product: str = "PRODUCE"
    quality: str = "STANDARD"

    @property
    def free(self) -> int:
        return self.capacity - self.used


@dataclass
class Contract:
    id: int
    supplier_id: int
    store_id: int
    qty: int
    offered: int
    duration: int
    start_tick: int | None
    end_tick: int
    status: str
    first_seen_tick: int = 0

    @property
    def submitted_tick(self) -> int:
        return self.end_tick - self.duration


@dataclass
class TeamSnap:
    score: int
    balance: int
    revenue: int


class World:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.team_name: str | None = None
        self.phase: str = "UNKNOWN"
        self.tick: int = 0
        self.game_name: str | None = None
        self.map_id: Any = None
        self.auction_settings: dict = {}
        self.stores: dict[int, StoreInfo] = {}
        self.store_by_name: dict[str, int] = {}
        self.zones: dict[int, ZoneInfo] = {}
        self.suppliers: dict[int, SupplierInfo] = {}
        self.lobby_teams: list[dict] = []
        self.leaderboard: dict[str, TeamSnap] = {}
        self.lb_history: dict[int, dict[str, TeamSnap]] = {}
        self.rating_history: dict[int, dict[int, float]] = {}   # tick -> store -> rating after tick
        self.my_market: dict[int, dict] = {}                     # store -> {rating, inv, used, shelf}
        self.inv_history: dict[int, dict[int, int]] = {}         # tick -> store -> inventory after shopping
        self.contracts: dict[int, Contract] = {}
        self.terminal_ids: set[int] = set()
        self.my_prices: dict[int, int] = {}                      # last price we set per store
        self.price_history: dict[int, dict[int, int]] = {}       # tick -> store -> price in force
        self.balance: int = 0
        self.closed_rounds: dict[int, dict] = {}                 # roundId -> closed auction event
        self.open_rounds: dict[int, dict] = {}

    # ------------------------------------------------------------------ map
    def load_world(self, rest: RestClient) -> bool:
        r = rest.get("/game/state")
        if not r.ok or not isinstance(r.data, dict):
            log.warning("game/state failed: %s %s", r.status, r.message)
            return False
        self.apply_game_state(r.data)
        # shelves (only stores we don't know yet)
        for sid, s in self.stores.items():
            if s.shelf <= 0:
                d = rest.get(f"/stores/{sid}")
                if d.ok and isinstance(d.data, dict):
                    s.shelf = int(d.data.get("shelfCapacity") or 0)
        self.refresh_suppliers(rest)
        return True

    def apply_game_state(self, gs: dict) -> None:
        self.phase = gs.get("phase", self.phase)
        self.tick = int(gs.get("tick") or 0)
        self.game_name = gs.get("gameName")
        self.map_id = gs.get("mapId")
        self.auction_settings = gs.get("auctionSettings") or self.auction_settings
        self.lobby_teams = gs.get("lobbyTeams") or self.lobby_teams
        for st in gs.get("stores") or []:
            sid = int(st["id"])
            s = self.stores.get(sid)
            if s is None:
                s = StoreInfo(id=sid, name=st["name"])
                self.stores[sid] = s
            s.name = st["name"]
            s.rating = float(st.get("rating") or s.rating)
            s.owner = st.get("owner")
            self.store_by_name[s.name] = sid
            for p in st.get("pricing") or []:
                if p and p.get("price") is not None and s.owner == self.team_name:
                    self.my_prices.setdefault(sid, int(p["price"]))
        zones = gs.get("zones") or []
        has_ids = any("storeIds" in z for z in zones)
        if zones and has_ids:
            for s in self.stores.values():
                s.zones = []
            for z in zones:
                zid = int(z["id"])
                zi = ZoneInfo(id=zid, name=z["name"], pop=int(z["population"]),
                              store_ids=[int(x) for x in (z.get("storeIds") or [])])
                self.zones[zid] = zi
                for sid in zi.store_ids:
                    if sid in self.stores:
                        self.stores[sid].zones.append(zid)
        elif zones:
            # older servers do not list the stores of a zone: keep what we learned (auction events,
            # zone-stats, cached map) and only refresh names/populations
            for z in zones:
                zid = int(z["id"])
                old = self.zones.get(zid)
                self.zones[zid] = ZoneInfo(id=zid, name=z["name"], pop=int(z["population"]),
                                           store_ids=list(old.store_ids) if old else [])

    # ------------------------------------------------------------------ zone membership fallbacks
    def learn_store_zones(self, sid: int, zone_names: list[str]) -> None:
        """Membership from an auction event (it lists the zones of the store being auctioned)."""
        by_name = {z.name: zid for zid, z in self.zones.items()}
        for zn in zone_names or []:
            zid = by_name.get(zn)
            if zid is None or sid not in self.stores:
                continue
            if sid not in self.zones[zid].store_ids:
                self.zones[zid].store_ids.append(sid)
            if zid not in self.stores[sid].zones:
                self.stores[sid].zones.append(zid)

    def membership_coverage(self) -> float:
        if not self.stores:
            return 0.0
        return sum(1 for s in self.stores.values() if s.zones) / len(self.stores)

    def membership_snapshot(self) -> dict:
        return {z.name: sorted(self.stores[s].name for s in z.store_ids if s in self.stores)
                for z in self.zones.values()}

    def apply_membership(self, snap: dict) -> int:
        """Apply a cached {zone name: [store names]} map (same map in an earlier game)."""
        n = 0
        for zid, z in self.zones.items():
            for sname in snap.get(z.name, []):
                sid = self.store_by_name.get(sname)
                if sid is not None:
                    before = len(z.store_ids)
                    self.learn_store_zones(sid, [z.name])
                    n += len(z.store_ids) - before
        return n

    def refresh_suppliers(self, rest: RestClient) -> None:
        r = rest.get("/suppliers")
        if r.ok and isinstance(r.data, list):
            for sp in r.data:
                sid = int(sp["id"])
                self.suppliers[sid] = SupplierInfo(
                    id=sid, name=sp.get("name", ""), price=int(sp["pricePerUnit"]),
                    capacity=int(sp["capacityPerTick"]), used=int(sp.get("usedCapacity") or 0),
                    product=sp.get("productCategory", "PRODUCE"), quality=sp.get("qualityTier", "STANDARD"))

    # ------------------------------------------------------------------ derived
    @property
    def avg_wholesale(self) -> float:
        if not self.suppliers:
            return 20.0
        return sum(s.price for s in self.suppliers.values()) / len(self.suppliers)

    @property
    def c_min(self) -> int:
        return min((s.price for s in self.suppliers.values()), default=0)

    def my_store_ids(self) -> list[int]:
        return sorted(sid for sid, s in self.stores.items() if s.owner and s.owner == self.team_name)

    def owned_store_ids(self) -> list[int]:
        return [sid for sid, s in self.stores.items() if s.owner]

    def stores_of(self, team: str) -> list[int]:
        return [sid for sid, s in self.stores.items() if s.owner == team]

    def zone_owned_members(self, zid: int) -> list[int]:
        return [sid for sid in self.zones[zid].store_ids if self.stores[sid].owner]

    def ratings_at(self, tick: int) -> dict[int, float]:
        """Ratings in force during shopping of `tick` = ratings after tick-1."""
        h = self.rating_history.get(tick - 1)
        if h:
            return h
        return {sid: s.rating for sid, s in self.stores.items()}

    # ------------------------------------------------------------------ events
    def on_tick(self, ev: dict) -> None:
        self.tick = int(ev.get("tick", self.tick))
        self.phase = ev.get("phase", self.phase)
        snap = {}
        for e in ev.get("leaderboard") or []:
            snap[e["teamName"]] = TeamSnap(int(e.get("score", 0)), int(e.get("balance", 0)),
                                           int(e.get("totalRevenue", 0)))
        if snap:
            self.leaderboard = snap
            self.lb_history[self.tick] = snap
            if self.team_name in snap:
                self.balance = snap[self.team_name].balance

    def on_zone_stats(self, ev: dict, tick: int) -> None:
        ratings = {}
        for z in ev.get("zones") or []:
            zid = int(z["zoneId"])
            if zid in self.zones:
                self.zones[zid].pop = int(z.get("population", self.zones[zid].pop))
            for st in z.get("stores") or []:
                sid = int(st["storeId"])
                s = self.stores.get(sid)
                if s is None:
                    s = StoreInfo(id=sid, name=st.get("storeName", str(sid)))
                    self.stores[sid] = s
                s.rating = float(st["rating"])
                s.owner = st.get("ownerTeam") or None
                ratings[sid] = s.rating
                if zid in self.zones and sid not in self.zones[zid].store_ids:
                    self.zones[zid].store_ids.append(sid)
                if zid not in s.zones:
                    s.zones.append(zid)
        if ratings:
            self.rating_history[tick] = ratings

    def on_market(self, ev: dict, tick: int) -> None:
        inv = {}
        for st in ev.get("stores") or []:
            sid = int(st["storeId"])
            qty = sum(int(i.get("quantity", 0)) for i in st.get("inventory") or [])
            self.my_market[sid] = {"rating": float(st["rating"]), "inv": qty,
                                   "used": int(st.get("usedShelfSpace", qty)),
                                   "shelf": int(st.get("shelfCapacity", 0))}
            inv[sid] = qty
            if sid in self.stores:
                self.stores[sid].owner = self.team_name
                if st.get("shelfCapacity"):
                    self.stores[sid].shelf = int(st["shelfCapacity"])
        self.inv_history[tick] = inv

    def on_contracts(self, ev: dict, tick: int) -> None:
        live_ids = set()
        for c in ev.get("contracts") or []:
            cid = int(c["contractId"])
            live_ids.add(cid)
            old = self.contracts.get(cid)
            self.contracts[cid] = Contract(
                id=cid, supplier_id=int(c["supplierId"]), store_id=int(c["storeId"]),
                qty=int(c["quantityPerTick"]), offered=int(c["offeredPrice"]),
                duration=int(c["durationTicks"]),
                start_tick=None if c.get("startTick") is None else int(c["startTick"]),
                end_tick=int(c["endTick"]), status=c["status"],
                first_seen_tick=old.first_seen_tick if old else tick)
        for cid in (ev.get("expired") or []) + (ev.get("cancelled") or []):
            self.terminal_ids.add(int(cid))
            self.contracts.pop(int(cid), None)
        # the event carries the full live snapshot: anything else is gone
        for cid in list(self.contracts):
            if cid not in live_ids:
                self.contracts.pop(cid, None)

    def live_contracts(self, store_id: int | None = None) -> list[Contract]:
        return [c for c in self.contracts.values()
                if c.status in ("QUEUED", "ACTIVE") and (store_id is None or c.store_id == store_id)]
