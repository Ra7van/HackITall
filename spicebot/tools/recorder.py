"""Record every game played on a server, one folder per game.

Runs next to the bot (never instead of it). With our team key it only uses REST, because a second
stream with our key would take over the bot's stream. With a spectator key it also records the
spectator stream, every store's price and the stock of owned stores. Never calls /admin.

python tools/recorder.py --server http://HOST:PORT --api-key OUR_KEY [--spectator-key KEY]

Per game: recordings/<host>/<YYYYmmdd-HHMMSS>_<gameName>/
  meta.json        first state seen, auction settings, suppliers, how it was recorded
  snapshots.jsonl  REST capture on every new tick / phase change / auction ownership change
  events.jsonl     spectator stream (only with --spectator-key)
  final.json       final leaderboard and state
  bot/             the bot's log lines (and raw events, if run with --record-raw) from this game
  theirs/          put logs shared by other teams here
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import queue
import sys
import threading
import time
from typing import Iterable
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # spicebot/
REPO = os.path.dirname(ROOT)
ACTIVE_PHASES = ("AUCTION", "PLAYING")


# ---------------------------------------------------------------------- pure logic (unit tested)
class GameTracker:
    """Decides, from successive /game/state payloads, when a new game starts, when to take a
    snapshot and when the game has finished."""

    def __init__(self) -> None:
        self.active = False
        self.key = None
        self.phase = None
        self.tick = None
        self.owners = None
        self.finished = False
        self.joined_mid_game = False

    def update(self, state: dict, now: float) -> list[str]:
        phase = state.get("phase")
        tick = state.get("tick")
        owners = tuple(sorted((s.get("id"), s.get("owner")) for s in state.get("stores") or []))
        if state.get("gameName") is None:
            # no published game (idle server), or the server dropped the name once the game finished:
            # never open a folder for it; keep updating the current game, if any
            if not self.active:
                return []
            key = self.key
        else:
            key = (state.get("gameName"), state.get("mapId"))
        new = (not self.active or key != self.key
               or (phase == "LOBBY" and self.phase in ("FINISHED", "AUCTION", "PLAYING")))
        actions: list[str] = []
        if new:
            actions += ["new_game", "snapshot"]
            self.active = True
            self.finished = False
            self.joined_mid_game = phase not in ("LOBBY", None)
        elif phase != self.phase or tick != self.tick or (phase == "AUCTION" and owners != self.owners):
            actions.append("snapshot")
        if phase == "FINISHED" and not self.finished:
            actions.append("finished")
            self.finished = True
        self.key, self.phase, self.tick, self.owners = key, phase, tick, owners
        return actions


def filter_bot_lines(lines: Iterable[str], t0: float, t1: float) -> list[str]:
    """Keep JSONL lines whose 't' (epoch seconds) is within [t0, t1]; skip anything unparsable."""
    out = []
    for line in lines:
        try:
            t = json.loads(line).get("t")
        except (ValueError, AttributeError):
            continue
        if isinstance(t, (int, float)) and t0 <= t <= t1:
            out.append(line.rstrip("\n"))
    return out


def game_folder_name(start: float, game_name: str | None) -> str:
    safe = "".join(c if c.isalnum() or c in "-." else "_" for c in (game_name or "game")).strip("_") or "game"
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(start)) + "_" + safe


# ---------------------------------------------------------------------- recorder
class GameFolder:
    def __init__(self, path: str, start: float, bot_t0: float) -> None:
        self.path = path
        self.start = start
        self.bot_t0 = bot_t0
        self.lock = threading.Lock()
        os.makedirs(os.path.join(path, "bot"), exist_ok=True)
        os.makedirs(os.path.join(path, "theirs"), exist_ok=True)
        self.snapshots = open(os.path.join(path, "snapshots.jsonl"), "a", encoding="utf-8")
        self.events = open(os.path.join(path, "events.jsonl"), "a", encoding="utf-8")

    def write_json(self, name: str, obj) -> None:
        with open(os.path.join(self.path, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1, default=str)

    def snapshot(self, rec: dict) -> None:
        with self.lock:
            self.snapshots.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            self.snapshots.flush()

    def event(self, rec: dict) -> None:
        with self.lock:
            self.events.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            self.events.flush()

    def close(self) -> None:
        with self.lock:
            self.snapshots.close()
            self.events.close()


class Recorder:
    def __init__(self, a: argparse.Namespace) -> None:
        sys.path.insert(0, ROOT)
        from spicebot.transport import RestClient, SseClient   # lazy: tests of the pure logic need no requests
        self.a = a
        self.view_key = a.spectator_key or a.api_key
        self.rest = RestClient(a.server, self.view_key)
        host = urlparse(a.server).netloc.replace(":", "_") or "server"
        self.base = os.path.join(a.out, host)
        os.makedirs(self.base, exist_ok=True)
        self.tracker = GameTracker()
        self.game: GameFolder | None = None
        self.prev_end = 0.0
        self.last_state: dict | None = None
        self.stop = threading.Event()
        self.events: "queue.Queue" = queue.Queue()
        self.sse = SseClient(a.server, a.spectator_key, self.events) if a.spectator_key else None
        self.session_events = open(os.path.join(self.base, "_events_outside_games.jsonl"), "a", encoding="utf-8")

    # -------------------------------------------------------------- stream (spectator only)
    def _drain_events(self) -> None:
        while not self.stop.is_set():
            try:
                name, data, recv = self.events.get(timeout=0.5)
            except queue.Empty:
                continue
            rec = {"t": round(recv / 1000.0, 3), "event": name, "data": data}
            g = self.game
            if g is not None:
                try:
                    g.event(rec)
                    continue
                except ValueError:      # folder closed between the check and the write
                    pass
            self.session_events.write(json.dumps(rec, default=str) + "\n")
            self.session_events.flush()

    # -------------------------------------------------------------- game folders
    def _open_game(self, state: dict, now: float) -> None:
        self._close_game(now)
        path = os.path.join(self.base, game_folder_name(now, state.get("gameName")))
        n = 2
        while os.path.exists(path):
            path = os.path.join(self.base, game_folder_name(now, state.get("gameName")) + f"_{n}")
            n += 1
        # if we joined late, also take the bot's earlier lines (bounded by the previous game's end)
        bot_t0 = max(self.prev_end, now - 3600) if self.tracker.joined_mid_game else now - 5
        self.game = GameFolder(path, now, bot_t0)
        sup = self.rest.get("/suppliers")
        self.game.write_json("meta.json", {
            "started_at": now, "server": self.a.server, "spectator": bool(self.a.spectator_key),
            "joined_mid_game": self.tracker.joined_mid_game, "state": state,
            "suppliers": sup.data if sup.ok else None})
        print(f"[recorder] new game -> {path}", flush=True)

    def _copy_bot_logs(self, now: float) -> None:
        g = self.game
        if g is None or not os.path.isdir(self.a.bot_logs):
            return
        for path in glob.glob(os.path.join(self.a.bot_logs, "*.jsonl")):
            try:
                if os.path.getmtime(path) < g.bot_t0:
                    continue
                with open(path, encoding="utf-8") as f:
                    lines = filter_bot_lines(f, g.bot_t0, now + 5)
            except OSError:
                continue
            if lines:
                try:
                    os.makedirs(os.path.join(g.path, "bot"), exist_ok=True)
                    with open(os.path.join(g.path, "bot", os.path.basename(path)), "w", encoding="utf-8") as out:
                        out.write("\n".join(lines) + "\n")
                except OSError as e:
                    print(f"[recorder] could not copy bot log {path}: {e}", flush=True)

    def _finish(self, state: dict, now: float) -> None:
        lb = self.rest.get("/leaderboard")
        self.game.write_json("final.json", {"t": now, "leaderboard": lb.data if lb.ok else None, "state": state})
        self._copy_bot_logs(now)
        print(f"[recorder] game finished, saved in {self.game.path}", flush=True)

    def _close_game(self, now: float) -> None:
        if self.game is None:
            return
        self._copy_bot_logs(now)
        self.game.close()
        self.prev_end = now
        self.game = None

    # -------------------------------------------------------------- snapshots
    def _snapshot(self, state: dict, now: float) -> None:
        phase = state.get("phase")
        rec = {"t": round(now, 3), "phase": phase, "tick": state.get("tick"), "state": state}
        if phase in ACTIVE_PHASES or phase == "FINISHED":
            lb = self.rest.get("/leaderboard")
            rec["leaderboard"] = lb.data if lb.ok else None
            sup = self.rest.get("/suppliers")
            rec["suppliers"] = sup.data if sup.ok else None
        tick = int(state.get("tick") or 0)
        if self.a.spectator_key and phase == "PLAYING" and tick % max(1, self.a.inventory_every) == 0:
            inv = {}
            for s in state.get("stores") or []:
                if s.get("owner"):
                    r = self.rest.get(f"/stores/{s['id']}")
                    if r.ok and isinstance(r.data, dict):
                        inv[s["id"]] = r.data.get("inventory")
            rec["inventory"] = inv
        self.game.snapshot(rec)

    # -------------------------------------------------------------- main loop
    def run(self) -> None:
        if self.sse:
            self.sse.start()
            threading.Thread(target=self._drain_events, daemon=True, name="events").start()
        print(f"[recorder] recording {self.a.server} into {self.base} "
              f"({'spectator' if self.a.spectator_key else 'team key, REST only'})", flush=True)
        backoff = 1.0
        try:
            while not self.stop.is_set():
                r = self.rest.get("/game/state", timeout=5.0)
                now = time.time()
                if not r.ok or not isinstance(r.data, dict):
                    print(f"[recorder] /game/state failed ({r.status} {r.message[:80]}); retrying", flush=True)
                    time.sleep(backoff)
                    backoff = min(10.0, backoff * 2)
                    continue
                backoff = 1.0
                state = r.data
                for action in self.tracker.update(state, now):
                    if action == "new_game":
                        self._open_game(state, now)
                    elif action == "snapshot":
                        self._snapshot(state, now)
                    elif action == "finished":
                        self._finish(state, now)
                self.last_state = state
                fast = state.get("phase") in ACTIVE_PHASES
                time.sleep((self.a.poll_ms if fast else self.a.idle_poll_ms) / 1000.0)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop.set()
            if self.sse:
                self.sse.stop_flag.set()
            self._close_game(time.time())
            self.session_events.close()
            print("[recorder] stopped", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Record every game on a server, one folder per game.")
    ap.add_argument("--server", required=True)
    ap.add_argument("--api-key", default=os.environ.get("SPICE_API_KEY"),
                    help="our team key (REST only; the bot keeps the stream); default: $SPICE_API_KEY")
    ap.add_argument("--spectator-key", help="spectator key, if the host gave us one")
    ap.add_argument("--out", default=os.path.join(REPO, "recordings"))
    ap.add_argument("--bot-logs", default=os.path.join(ROOT, "logs"))
    ap.add_argument("--poll-ms", type=int, default=1000, help="poll interval during AUCTION / PLAYING")
    ap.add_argument("--idle-poll-ms", type=int, default=3000, help="poll interval in LOBBY / FINISHED")
    ap.add_argument("--inventory-every", type=int, default=2, help="ticks between stock reads (spectator only)")
    a = ap.parse_args()
    if not (a.api_key or a.spectator_key):
        ap.error("give --api-key and/or --spectator-key")
    import signal
    # `kill` (SIGTERM) finishes the current game folder like Ctrl+C does
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    Recorder(a).run()


if __name__ == "__main__":
    main()
