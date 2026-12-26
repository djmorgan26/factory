"""The go-between behind `--sabotage`: it breaks only what it says and passes the rest on."""

import http.client
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import factory.readiness

SCRIPT = Path(factory.readiness.__file__).with_name("files") / "saboteur.py"


class App(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.seen.append((self.raw_requestline, self.headers["X-Odd"], body))
        self.send_response(201)
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def start():
    """The app listens on 127.0.0.2 and the go-between on 127.0.0.1, at the same port."""
    running = []

    def begin(fault):
        app = HTTPServer(("127.0.0.2", 0), App)
        port = app.server_port
        threading.Thread(target=app.serve_forever, daemon=True).start()
        command = [sys.executable, str(SCRIPT), str(port), "127.0.0.2", fault, "127.0.0.1"]
        process = subprocess.Popen(command)
        running.append((app, process))
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                return port
            except OSError:
                time.sleep(0.1)
        raise AssertionError("the go-between did not start")

    yield begin
    for app, process in running:
        process.kill()
        process.wait()
        app.shutdown()
        app.server_close()


def post(port, path="/a", body=b"hi"):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", path, body, {"X-Odd": "caf\xe9"})
    reply = connection.getresponse()
    return reply.status, dict(reply.getheaders()), reply.read()


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS has no 127.0.0.2")
def test_requests_pass_through_as_sent_and_only_protections_go(start):
    port = start("unprotected")
    status, headers, body = post(port, "/a%00?q=%zz&x=http://elsewhere/", b"\x00\xff")
    assert (status, body) == (201, b"\x00\xff")
    assert "X-Frame-Options" not in headers and "2.2.8" in headers["Server"]
    line, odd, sent = App.seen[-1]
    assert line == b"POST /a%00?q=%zz&x=http://elsewhere/ HTTP/1.1\r\n"
    assert (odd, sent) == ("caf\xe9", b"\x00\xff")


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS has no 127.0.0.2")
def test_every_third_request_fails(start):
    port = start("errors")
    assert [post(port)[0] for _ in range(6)] == [201, 201, 500, 201, 201, 500]
