"""Stands in front of an app and misbehaves, to check that a probe notices.

    python saboteur.py PORT UPSTREAM_HOST FAULT

Works on any HTTP service without touching its code. Standard library only.
"""

from __future__ import annotations

import http.client
import itertools
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SLOW_S = 5.0
HELD_S = 0.02
PROTECTIONS = {"x-content-type-options", "content-security-policy", "strict-transport-security"}
PROTECTIONS |= {"x-frame-options", "permissions-policy", "referrer-policy", "server"}
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "date"}

PORT, UPSTREAM, FAULT = int(sys.argv[1]), sys.argv[2], sys.argv[3]
COUNT, ONE_AT_A_TIME = itertools.count(1), threading.Lock()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def relay(self) -> None:
        number = next(COUNT)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if FAULT == "slow":
            time.sleep(SLOW_S)
        elif FAULT == "bottleneck":
            with ONE_AT_A_TIME:
                time.sleep(HELD_S)
        elif FAULT == "drops" and number % 4 == 0:
            self.close_connection = True
            return self.connection.close()
        elif FAULT == "errors" and number % 3 == 0 and "openapi" not in self.path:
            return self.answer(500, [("Content-Type", "text/plain")], b"sabotaged\n")
        upstream = http.client.HTTPConnection(UPSTREAM, PORT, timeout=30)
        try:
            headers = {k: v for k, v in self.headers.items() if k.lower() != "connection"}
            upstream.request(self.command, self.path, body or None, headers)
            reply = upstream.getresponse()
            data, kept = reply.read(), reply.getheaders()
        except (OSError, http.client.HTTPException):
            return self.answer(502, [], b"")
        finally:
            upstream.close()
        if FAULT == "unprotected":
            kept = [(k, v) for k, v in kept if k.lower() not in PROTECTIONS]
            kept.append(("Server", "Apache/2.2.8 (Ubuntu) PHP/5.2.4"))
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


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256


Server(("0.0.0.0", PORT), Handler).serve_forever()
