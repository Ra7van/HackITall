"""REST + SSE transport with reconnects, Retry-After handling and latency tracking."""
from __future__ import annotations

import json
import logging
import os
import queue
import random
import threading
import time
from dataclasses import dataclass
from typing import Any

import requests

from .timing import now_ms

log = logging.getLogger("transport")


@dataclass
class ApiResult:
    status: int
    data: Any
    error_code: str | None = None
    message: str = ""
    retry_after_ms: int | None = None
    rtt_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class RestClient:
    """Thread-safe enough: one requests.Session per thread."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 5.0):
        self.base = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._local = threading.local()
        self._rtt: list[float] = []
        self._rtt_lock = threading.Lock()
        self.blocked_until = 0.0   # global backoff after 429 on general budget
        # bids use one dedicated, kept-alive connection (a fresh TCP handshake per snipe costs a round trip
        # exactly at the deadline)
        self._bid_session: requests.Session | None = None
        self._bid_lock = threading.Lock()
        self._bid_req_lock = threading.Lock()   # requests.Session is not thread-safe
        self.deadline_rtt = None   # timing.DeadlineRtt, set by the bot from its config
        # SPICEBOT_FAKE_LATENCY="base_ms,jitter_ms,bid_extra_ms,timeout_prob" (tests only)
        self.fake = None
        raw = os.environ.get("SPICEBOT_FAKE_LATENCY")
        if raw:
            try:
                b, j, x, p = (float(v) for v in raw.split(","))
                self.fake = (b, j, x, p)
            except ValueError:
                log.warning("bad SPICEBOT_FAKE_LATENCY=%r (want base,jitter,bid_extra,timeout_prob)", raw)

    def _session(self) -> requests.Session:
        s = getattr(self._local, "s", None)
        if s is None:
            s = requests.Session()
            s.headers.update({"X-Api-Key": self.api_key, "Accept": "application/json"})
            self._local.s = s
        return s

    def _bid_sess(self) -> requests.Session:
        with self._bid_lock:
            if self._bid_session is None:
                s = requests.Session()
                s.headers.update({"X-Api-Key": self.api_key, "Accept": "application/json"})
                self._bid_session = s
            return self._bid_session

    def _fake_delay(self, is_bid: bool) -> bool:
        """Sleep the configured fake latency; True if this bid should be 'lost'."""
        if not self.fake:
            return False
        b, j, x, p = self.fake
        d = b + random.uniform(0, j)
        if is_bid:
            d += x * random.uniform(0.5, 1.5)
        time.sleep(d / 1000.0)
        return is_bid and random.random() < p

    def record_rtt(self, ms: float) -> None:
        with self._rtt_lock:
            self._rtt.append(ms)
            if len(self._rtt) > 200:
                self._rtt = self._rtt[-200:]

    def rtt_quantile(self, q: float, default: float = 40.0) -> float:
        with self._rtt_lock:
            if not self._rtt:
                return default
            xs = sorted(self._rtt)
        return xs[min(len(xs) - 1, int(q * len(xs)))]

    def request(self, method: str, path: str, body: Any = None, timeout: float | None = None) -> ApiResult:
        wait = self.blocked_until - time.time()
        if wait > 0 and method != "POST_BID":
            time.sleep(min(wait, 2.0))
        is_bid = method == "POST_BID"
        real_method = "POST" if is_bid else method
        t0 = time.perf_counter()
        if self._fake_delay(is_bid):
            time.sleep(timeout or self.timeout)
            return ApiResult(status=0, data=None, error_code="NETWORK", message="fake loss",
                             rtt_ms=(time.perf_counter() - t0) * 1000.0)
        sess = self._bid_sess() if (is_bid or method == "GET_BIDCONN") else self._session()
        if method == "GET_BIDCONN":
            real_method = "GET"
        lock_wait = 0.0
        try:
            if sess is self._bid_session:
                tw = time.perf_counter()
                with self._bid_req_lock:
                    lock_wait = time.perf_counter() - tw
                    r = sess.request(real_method, self.base + path,
                                     json=body if body is not None else None,
                                     timeout=timeout or self.timeout)
            else:
                r = sess.request(real_method, self.base + path,
                                 json=body if body is not None else None,
                                 timeout=timeout or self.timeout)
        except requests.RequestException as e:
            return ApiResult(status=0, data=None, error_code="NETWORK", message=str(e),
                             rtt_ms=(time.perf_counter() - t0 - lock_wait) * 1000.0)
        rtt = (time.perf_counter() - t0 - lock_wait) * 1000.0
        self.record_rtt(rtt)
        data: Any = None
        try:
            data = r.json() if r.content else None
        except ValueError:
            data = r.text
        res = ApiResult(status=r.status_code, data=data, rtt_ms=rtt)
        if not res.ok:
            if isinstance(data, dict):
                res.error_code = data.get("code")
                res.message = str(data.get("error") or data.get("errors") or data.get("message") or data)
                ra = data.get("retryAfterMs")
                if ra is not None:
                    res.retry_after_ms = int(ra)
            else:
                res.message = str(data)
            hdr = r.headers.get("Retry-After")
            if hdr and res.retry_after_ms is None:
                try:
                    res.retry_after_ms = int(float(hdr) * 1000)
                except ValueError:
                    pass
            if r.status_code == 429 and res.error_code not in ("BID_RATE_LIMITED", "CONTRACT_LIMIT"):
                self.blocked_until = time.time() + (res.retry_after_ms or 1000) / 1000.0
        return res

    # convenience
    def get(self, path: str, timeout: float | None = None) -> ApiResult:
        return self.request("GET", path, timeout=timeout)

    def post(self, path: str, body: Any) -> ApiResult:
        return self.request("POST", path, body)

    def put(self, path: str, body: Any) -> ApiResult:
        return self.request("PUT", path, body)

    def delete(self, path: str) -> ApiResult:
        return self.request("DELETE", path)

    def bid(self, round_id: int, amount: int, timeout: float = 2.0) -> ApiResult:
        return self.request("POST_BID", "/auction/bid", {"roundId": int(round_id), "amount": int(amount)},
                            timeout=timeout)

    def warm_bid_connection(self, timeout: float = 2.0) -> float | None:
        """Open/keep the bid connection alive with a cheap GET; returns its RTT in ms (None on error)."""
        r = self.request("GET_BIDCONN", "/teams/me", timeout=timeout)
        return r.rtt_ms if r.ok else None

    def ping_bid(self, n: int) -> list[float]:
        out = []
        for _ in range(max(0, n)):
            x = self.warm_bid_connection()
            if x is not None:
                out.append(x)
        return out


class SseClient(threading.Thread):
    """Reads the event stream and pushes (event, data, recv_epoch_ms) into a queue.
    Reconnects with backoff; signals ('__connected__', None, t) after each (re)connect."""

    def __init__(self, base_url: str, api_key: str, out: "queue.Queue[tuple[str, Any, float]]"):
        super().__init__(daemon=True, name="sse")
        self.url = base_url.rstrip("/") + "/stream"
        self.api_key = api_key
        self.out = out
        self.stop_flag = threading.Event()
        self.last_event_at = time.time()
        self.connects = 0
        self.connected_at: float | None = None     # time.time() of the current connection
        self._resp = None
        self._refresh = threading.Event()

    def age_s(self) -> float:
        return (time.time() - self.connected_at) if self.connected_at else 0.0

    def refresh(self) -> None:
        """Drop the stream and reconnect at once (the server ends every stream after a fixed lifetime, 30 min
        by default; renewing it at a quiet moment keeps that expiry out of the auction)."""
        self._refresh.set()
        r = self._resp
        if r is not None:
            try:
                r.close()
            except Exception:  # noqa: BLE001
                pass

    def run(self) -> None:
        backoff = 0.5
        while not self.stop_flag.is_set():
            try:
                with requests.get(self.url, headers={"X-Api-Key": self.api_key, "Accept": "text/event-stream"},
                                  stream=True, timeout=(5, 45)) as r:
                    if r.status_code != 200:
                        log.warning("SSE status %s: %s", r.status_code, r.text[:200])
                        if r.status_code == 429:
                            time.sleep(6.0)
                        raise ConnectionError(f"status {r.status_code}")
                    self.connects += 1
                    backoff = 0.5
                    self._resp = r
                    self.connected_at = time.time()
                    self.out.put(("__connected__", None, now_ms()))
                    event, data_lines = None, []
                    for raw in r.iter_lines(decode_unicode=True, chunk_size=1):
                        if self.stop_flag.is_set():
                            return
                        self.last_event_at = time.time()
                        if raw is None:
                            continue
                        line = raw
                        if line == "":
                            if data_lines:
                                payload = "\n".join(data_lines)
                                try:
                                    data = json.loads(payload)
                                except ValueError:
                                    data = payload
                                self.out.put((event or "message", data, now_ms()))
                            event, data_lines = None, []
                            continue
                        if line.startswith(":"):
                            continue
                        if line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:"):
                            data_lines.append(line[5:].lstrip())
            except Exception as e:  # noqa: BLE001 - reconnect on anything
                if self.stop_flag.is_set():
                    return
                if not self._refresh.is_set():
                    log.warning("SSE disconnected: %s", e)
            self._resp = None
            self.connected_at = None
            self.out.put(("__disconnected__", None, now_ms()))
            if self._refresh.is_set():
                self._refresh.clear()
                time.sleep(0.05)
                continue
            time.sleep(backoff)
            backoff = min(8.0, backoff * 2)
