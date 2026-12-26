"""The shop over HTTP: `python -m shop.api`. Standard library only."""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from shop.cart import Cart
from shop.catalog import Catalog
from shop.tax import tax_for

REGIONS = ["CA", "NY", "TX"]
MAX_BODY = 64 * 1024
MAX_LINES = 50
MAX_QUANTITY = 1000
CATALOG = Catalog.load()
SKUS = CATALOG.skus()


class BadRequest(ValueError):
    """The caller sent something the API does not accept."""


def quote(body: object) -> dict:
    """Price a list of items. Raises BadRequest for anything outside the schema."""
    if not isinstance(body, dict) or set(body) - {"items", "region"} or "items" not in body:
        raise BadRequest("expected an object with items and an optional region")
    items, region = body["items"], body.get("region", "")
    if "region" in body and region not in REGIONS:
        raise BadRequest(f"region must be one of {', '.join(REGIONS)}")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_LINES:
        raise BadRequest(f"items must be a list of 1 to {MAX_LINES}")
    cart = Cart(CATALOG)
    for item in items:
        if not isinstance(item, dict) or set(item) != {"sku", "quantity"}:
            raise BadRequest("each item needs exactly sku and quantity")
        cart.add(_sku(item["sku"]), _quantity(item["quantity"]))
    subtotal = cart.total()
    tax = tax_for(subtotal, region).quantize(Decimal("0.01"))
    return {"subtotal": str(subtotal), "tax": str(tax), "total": str(subtotal + tax)}


def _sku(value: object) -> str:
    if not isinstance(value, str) or value not in CATALOG:
        raise BadRequest("unknown sku")
    return value


def _quantity(value: object) -> int:
    whole = isinstance(value, int | float) and not isinstance(value, bool)
    if not whole or not 1 <= value <= MAX_QUANTITY or value != int(value):
        raise BadRequest(f"quantity must be a whole number from 1 to {MAX_QUANTITY}")
    return int(value)


def _json(schema: dict, description: str) -> dict:
    return {"description": description, "content": {"application/json": {"schema": schema}}}


def openapi() -> dict:
    money = {"type": "string", "pattern": r"^\d+\.\d{2}$"}
    error = {
        "type": "object",
        "required": ["error"],
        "properties": {"error": {"type": "string"}},
    }
    product = {
        "type": "object",
        "required": ["sku", "name", "price"],
        "properties": {"sku": {"type": "string"}, "name": {"type": "string"}, "price": money},
    }
    item = {
        "type": "object",
        "additionalProperties": False,
        "required": ["sku", "quantity"],
        "properties": {
            "sku": {"type": "string", "enum": SKUS},
            "quantity": {"type": "integer", "minimum": 1, "maximum": MAX_QUANTITY},
        },
    }
    order = {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {"type": "array", "minItems": 1, "maxItems": MAX_LINES, "items": item},
            "region": {"type": "string", "enum": REGIONS},
        },
    }
    price = {
        "type": "object",
        "required": ["subtotal", "tax", "total"],
        "properties": {"subtotal": money, "tax": money, "total": money},
    }
    return {
        "openapi": "3.1.0",
        "info": {"title": "Practice shop", "version": "1.0.0"},
        "paths": {
            "/products": {
                "get": {
                    "operationId": "listProducts",
                    "responses": {"200": _json({"type": "array", "items": product}, "Products")},
                }
            },
            "/quote": {
                "post": {
                    "operationId": "quote",
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": order}},
                    },
                    "responses": {
                        "200": _json(price, "The price"),
                        "400": _json(error, "Not a valid order"),
                        "413": _json(error, "Too large"),
                        "415": _json(error, "Not JSON"),
                    },
                }
            },
        },
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "shop", ""
    timeout = 15  # a caller that stalls does not hold a thread for long
    stopping = threading.Event()

    ROUTES = {"/healthz": "GET", "/products": "GET", "/openapi.json": "GET", "/quote": "POST"}

    def handle_any(self) -> None:
        body, problem = self._body()
        path = self.path.split("?", 1)[0]
        method = self.ROUTES.get(path)
        if problem:
            self.close_connection = True
            self._send(*problem)
        elif method is None:
            self._send(404, {"error": "not found"})
        elif self.command != method:
            self._send(405, {"error": f"use {method}"}, {"Allow": method})
        elif path == "/healthz":
            stopping = self.stopping.is_set()
            self._send(503 if stopping else 200, {"status": "stopping" if stopping else "ok"})
        elif path == "/products":
            products = [CATALOG.get(sku) for sku in SKUS]
            self._send(
                200, [{"sku": p.sku, "name": p.name, "price": str(p.price)} for p in products]
            )
        elif path == "/openapi.json":
            self._send(200, openapi())
        else:
            self._quote(body)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = handle_any
    do_TRACE = do_QUERY = handle_any

    def _body(self) -> tuple[bytes, tuple[int, dict] | None]:
        if self.headers.get("Transfer-Encoding"):
            return b"", (411, {"error": "send a Content-Length"})
        length = self.headers.get("Content-Length", "0")
        if not length.isascii() or not length.isdigit():
            return b"", (400, {"error": "bad Content-Length"})
        if int(length) > MAX_BODY:
            return b"", (413, {"error": f"the body may be at most {MAX_BODY} bytes"})
        return self.rfile.read(int(length)), None

    def _quote(self, body: bytes) -> None:
        kind = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if kind != "application/json":
            return self._send(415, {"error": "send application/json"})
        try:
            self._send(200, quote(json.loads(body)))
        except (ValueError, RecursionError) as exc:  # bad JSON and bad UTF-8 are ValueErrors
            message = str(exc) if isinstance(exc, BadRequest) else "the body is not valid JSON"
            self._send(400, {"error": message})

    def _send(self, status: int, body: object, headers: dict[str, str] | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if self.stopping.is_set() or self.close_connection:
            self.send_header("Connection", "close")  # callers move to another replica
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256


def main() -> None:
    server = Server(("0.0.0.0", int(os.environ.get("PORT", "8000"))), Handler)
    drain_s = float(os.environ.get("DRAIN_SECONDS", "5"))

    def stop(*_) -> None:
        """Say 'not ready', keep serving while traffic moves away, then stop."""
        Handler.stopping.set()
        threading.Thread(target=lambda: (time.sleep(drain_s), server.shutdown())).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    server.serve_forever()


if __name__ == "__main__":
    main()
