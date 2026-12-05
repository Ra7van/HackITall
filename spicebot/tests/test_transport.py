import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from spicebot.transport import RestClient


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"      # keep-alive
    ports: list = []

    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        _Handler.ports.append(("GET", self.client_address[1]))
        self._reply(200, {"name": "t"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        _Handler.ports.append(("POST", self.client_address[1]))
        if body.get("amount", 0) < 10:
            self._reply(400, {"code": "BID_TOO_LOW", "error": "high bid of 10"})
        else:
            self._reply(200, {"ok": True})

    def log_message(self, *a):
        pass


class TransportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        _Handler.ports.clear()
        os.environ.pop("SPICEBOT_FAKE_LATENCY", None)

    def test_bids_share_one_warm_connection(self):
        rc = RestClient(self.url, "k")
        self.assertIsNotNone(rc.warm_bid_connection())
        r1 = rc.bid(1, 20)
        r2 = rc.bid(1, 5)
        self.assertTrue(r1.ok)
        self.assertEqual(r2.error_code, "BID_TOO_LOW")
        self.assertIn("high bid of 10", r2.message)
        self.assertEqual(len({p for _, p in _Handler.ports}), 1)

    def test_bid_session_separate_from_general(self):
        rc = RestClient(self.url, "k")
        rc.get("/game/state")
        rc.bid(1, 20)
        self.assertEqual(len({p for _, p in _Handler.ports}), 2)

    def test_ping_bid(self):
        rc = RestClient(self.url, "k")
        xs = rc.ping_bid(3)
        self.assertEqual(len(xs), 3)
        self.assertTrue(all(x > 0 for x in xs))

    def test_fake_loss(self):
        os.environ["SPICEBOT_FAKE_LATENCY"] = "0,0,0,1.0"
        rc = RestClient(self.url, "k")
        r = rc.bid(1, 20, timeout=0.05)
        self.assertEqual(r.status, 0)
        self.assertEqual(r.error_code, "NETWORK")
        self.assertEqual(_Handler.ports, [])
        self.assertIsNotNone(rc.warm_bid_connection())    # GETs are never lost

    def test_network_error(self):
        rc = RestClient("http://127.0.0.1:1", "k")
        r = rc.bid(1, 20, timeout=0.2)
        self.assertEqual(r.error_code, "NETWORK")
        self.assertIsNone(rc.warm_bid_connection(timeout=0.2))


if __name__ == "__main__":
    unittest.main()
