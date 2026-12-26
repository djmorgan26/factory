"""Stands in front of a service and misbehaves, so a test can see what happens next.

    python saboteur.py UPSTREAM_HOST FAULT [--http PORT] [--raw PORT ...] [--listen ADDRESS]

On an --http port it understands requests, to check that a probe notices a broken app. On a
--raw port it passes any protocol on, to show an app a broken dependency. Writing a fault's
name to FAULT_FILE changes it at once. Standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import itertools
import re
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer

HTTP_FAULTS = ["fine", "errors", "slow", "bottleneck", "drops", "unprotected", "shared"]
HTTP_FAULTS += ["inaccessible", "hollow"]
RAW_FAULTS = ["fine", "errors", "slow", "down", "drops", "bottleneck"]
SLOW_S = 5.0
HELD_S = 0.02
PROTECTIONS = {"x-content-type-options", "content-security-policy", "strict-transport-security"}
PROTECTIONS |= {"x-frame-options", "permissions-policy", "referrer-policy", "server"}
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "date"}
HTTP_REQUEST = re.compile(rb"[A-Z]+ \S+ HTTP/1")
FAILED = b"HTTP/1.1 500 Broken\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"

parser = argparse.ArgumentParser()
parser.add_argument("upstream")
parser.add_argument("fault", choices=sorted({*HTTP_FAULTS, *RAW_FAULTS}))
parser.add_argument("--http", type=int)
parser.add_argument("--raw", type=int, nargs="*", default=[])
parser.add_argument("--listen", default="0.0.0.0")
parser.add_argument("--fault-file", type=Path, default=Path("/tmp/fault"))
ARGS = parser.parse_args()
COUNT, ONE_AT_A_TIME, REMEMBERED = itertools.count(1), threading.Lock(), {}


def fault() -> str:
    try:
        return ARGS.fault_file.read_text().strip() or ARGS.fault
    except OSError:
        return ARGS.fault


class Http(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def relay(self) -> None:
        number, now = next(COUNT), fault()
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if now == "slow":
            time.sleep(SLOW_S)
        elif now == "bottleneck":
            with ONE_AT_A_TIME:
                time.sleep(HELD_S)
        elif now == "drops" and number % 4 == 0:
            self.close_connection = True
            return self.connection.close()
        elif now == "errors" and number % 3 == 0 and "openapi" not in self.path:
            return self.answer(500, [("Content-Type", "text/plain")], b"sabotaged\n")
        elif now == "hollow" and (
            self.command != "GET" or self.headers.get("Sec-Fetch-Dest", "document") != "document"
        ):
            return self.answer(500, [("Content-Type", "text/plain")], b"sabotaged\n")
        elif now == "shared" and self.path in REMEMBERED:
            return self.answer(*REMEMBERED[self.path])
        dropped = {"connection", *(["accept-encoding"] if now == "inaccessible" else [])}
        # The caller's own bytes, so odd input reaches the app as odd as it was sent.
        lines = [f"{k}: {v}\r\n" for k, v in self.headers.items() if k.lower() not in dropped]
        head = "".join([*lines, "Connection: close\r\n\r\n"]).encode("latin-1")
        try:
            with socket.create_connection((ARGS.upstream, ARGS.http), timeout=30) as upstream:
                upstream.sendall(self.raw_requestline + head + body)
                reply = http.client.HTTPResponse(upstream, method=self.command)
                reply.begin()
                data, kept = reply.read(), reply.getheaders()
        except (OSError, http.client.HTTPException):
            return self.answer(502, [], b"")
        if now == "unprotected":
            kept = [(k, v) for k, v in kept if k.lower() not in PROTECTIONS]
            kept.append(("Server", "Apache/2.2.8 (Ubuntu) PHP/5.2.4"))
        elif now == "inaccessible" and reply.headers.get_content_type() == "text/html":
            data += b"<button></button><img src=x>"  # no words for a screen reader to say
        elif now == "shared" and self.command == "GET" and reply.status == 200:
            REMEMBERED[self.path] = (200, kept, data)
        return self.answer(reply.status, kept, data)

    def answer(self, status: int, headers: list[tuple[str, str]], data: bytes) -> None:
        self.send_response_only(status)
        for name, value in headers:
            if name.lower() not in HOP:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def __getattr__(self, name: str):
        if name.startswith("do_"):  # whatever the method, pass it on
            return self.relay
        raise AttributeError(name)

    def log_message(self, *args) -> None:
        pass


class Raw(BaseRequestHandler):
    """One connection, passed on in both directions until one side ends or a fault cuts it."""

    def handle(self) -> None:
        now = fault()
        if now == "down" or (now == "drops" and next(COUNT) % 4 == 0):
            return cut(self.request)
        try:
            upstream = socket.create_connection((ARGS.upstream, self.server.server_port), 10)
        except OSError:
            return cut(self.request)
        ends = (self.request, upstream)
        back = threading.Thread(target=self.pump, args=(upstream, self.request, ends, False))
        back.start()
        self.pump(self.request, upstream, ends, True)
        back.join()
        upstream.close()
        return None

    def pump(self, source, target, ends, asking: bool) -> None:
        source.settimeout(0.5)  # so an idle connection is cut too when the service goes down
        answered = 0.0
        while True:
            try:
                data = source.recv(65536)
            except TimeoutError:
                if fault() == "down":
                    return cut(*ends)
                continue
            except OSError:
                return cut(*ends)
            now = fault()
            if now == "down":
                return cut(*ends)
            if now == "errors" and asking and data:
                if HTTP_REQUEST.match(data):
                    with contextlib.suppress(OSError):
                        source.sendall(FAILED)
                        source.shutdown(socket.SHUT_WR)
                    return cut(target)
                return cut(*ends)
            if now == "slow" and not asking and data and time.monotonic() - answered > 0.2:
                time.sleep(SLOW_S)
            if now == "bottleneck" and asking and data:
                with ONE_AT_A_TIME:
                    time.sleep(HELD_S)
            answered = time.monotonic()
            try:
                if not data:
                    return target.shutdown(socket.SHUT_WR)
                target.sendall(data)
            except OSError:
                return cut(*ends)


def cut(*ends: socket.socket) -> None:
    """End connections the hard way, as a crashed service does."""
    for end in ends:
        with contextlib.suppress(OSError):
            end.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            end.shutdown(socket.SHUT_RDWR)


class HttpServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256


class RawServer(ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 256
    allow_reuse_address = True

    def __init__(self, address, handler) -> None:
        super().__init__(address, handler)
        self.server_port = address[1]


servers = [RawServer((ARGS.listen, port), Raw) for port in ARGS.raw]
if ARGS.http:
    servers.append(HttpServer((ARGS.listen, ARGS.http), Http))
threads = [threading.Thread(target=server.serve_forever) for server in servers]
for thread in threads:
    thread.start()
