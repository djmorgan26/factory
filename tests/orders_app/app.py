"""A small service with sign-in and a dependency, for the cluster tests. BUG plants a fault.

python app.py           the orders service, on 8000
python app.py store     the stock service it depends on, on 9000
"""

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUG = os.environ.get("BUG", "")
TOKENS = {os.environ.get(f"{name}_TOKEN"): name.lower() for name in ("ALICE", "BOB")}
BROKEN = []
LEAK = []
ONE_AT_A_TIME = threading.Lock()

SIGNED_IN = {"200": {"description": "ok"}, "401": {"description": "not signed in"}}
SCHEMA = {
    "openapi": "3.1.0",
    "info": {"title": "Orders", "version": "1"},
    "components": {
        "securitySchemes": {
            "bearer": {"type": "http", "scheme": "bearer"},
            "key": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
        }
    },
    "security": [{"bearer": []}, {"key": []}],
    "paths": {"/orders": {"get": {"responses": SIGNED_IN}}},
}


def stock() -> tuple[int, dict]:
    """The store's answer, or a clear "not now" within two seconds."""
    if BUG == "stays-down" and BROKEN:
        return 503, {"error": "store is down"}
    try:
        timeout = 60 if BUG == "hangs" else 1
        with urllib.request.urlopen("http://store:9000/", timeout=timeout) as reply:
            return 200, json.load(reply)
    except (OSError, urllib.error.URLError, ValueError):
        BROKEN.append(True)
        return 503, {"error": "store is down"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def user(self) -> str | None:
        bearer = (self.headers["Authorization"] or "").removeprefix("Bearer ")
        return TOKENS.get(self.headers["X-API-Key"] or bearer or "nobody")

    def do_GET(self) -> None:
        user = self.user()
        if self.path == "/openapi.json":
            return self.answer(200, SCHEMA)
        if self.path == "/price":
            if BUG == "leaks":
                LEAK.append(bytearray(60_000))
            if BUG == "ceiling":  # 20 ms each and one at a time: 50 a second, never more
                with ONE_AT_A_TIME:
                    time.sleep(0.02)
            return self.answer(200, {"price": 3})
        if self.path == "/stock":
            return self.answer(*stock())
        if user is None:
            print("refused:", dict(self.headers), flush=True)  # a careless log, on purpose
            return self.answer(401, {"error": "sign in"})
        if self.path == "/orders":
            return self.answer(200, {"orders": []})
        if self.path == "/orders/of/alice":
            allowed = user == "alice" or BUG == "open-orders"
            return self.answer(200 if allowed else 403, {"user": "alice"} if allowed else {})
        return self.answer(404, {})

    def do_TRACE(self) -> None:
        self.send_response(405)
        self.send_header("Allow", "GET")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_QUERY = do_TRACE

    def answer(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response_only(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


class Store(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"pens": 3}')

    def log_message(self, *args) -> None:
        pass


store = sys.argv[1:] == ["store"]
address = ("0.0.0.0", 9000 if store else 8000)
ThreadingHTTPServer(address, Store if store else Handler).serve_forever()
