"""A help desk with a page, a queue and workers. BUG plants a fault that a probe must catch.

python app.py web|queue|worker
"""

import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUG = os.environ.get("BUG", "")
LEASE_S = 3
PAGE = """<!doctype html><html lang="en"><head><title>Help desk</title></head><body><main>
<h1>Help desk</h1><form id="ask">LABEL<input id="question"><button>Ask</button></form>
<p role="status" id="answer"></p></main><script>
document.getElementById("ask").onsubmit = async (event) => {
  event.preventDefault();
  const sent = await fetch("/jobs", {method: "POST", body: JSON.stringify({id: question.value})});
  document.getElementById("answer").textContent = sent.ok ? "WORDS" : "Try again";
};</script></body></html>"""
PAGE = PAGE.replace("LABEL", "" if BUG == "no-label" else '<label for="question">Question</label>')
PAGE = PAGE.replace("WORDS", "undefined" if BUG == "wrong-words" else "We will answer soon")

LOCK = threading.Lock()
WAITING: dict[str, float] = {}  # job: when it may be taken
HANDLED: list[str] = []


def take() -> list[str]:
    now = time.monotonic()
    with LOCK:
        jobs = [job for job, free_at in WAITING.items() if free_at <= now][:10]
        for job in jobs:
            WAITING[job] = now + LEASE_S  # another worker gets it if this one dies
            if BUG == "loses-work":
                del WAITING[job]
    return jobs


def done(job: str) -> None:
    with LOCK:
        if BUG == "repeats-work" or job not in HANDLED:
            HANDLED.append(job)


def ask(path: str, data: dict | None = None) -> object:
    body = json.dumps(data).encode() if data is not None else None
    with urllib.request.urlopen("http://queue:9000" + path, body, timeout=5) as reply:
        return json.load(reply)


class Desk(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    role = sys.argv[1] if len(sys.argv) > 1 else "web"

    def do_GET(self) -> None:
        if self.role == "queue":
            return self.answer(take() if self.path == "/take" else HANDLED)
        if self.path == "/jobs/handled":
            return self.answer(ask("/handled"))
        return self.answer(PAGE) if self.path == "/" else self.answer("not found", 404)

    def do_POST(self) -> None:
        job = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["id"]
        if self.role == "web":
            ask("/add", {"id": job})
        elif self.path == "/add":
            with LOCK:
                WAITING[job] = 0.0
        elif self.path == "/done":
            done(job)
        else:  # /forget: the worker is finished with it
            with LOCK:
                WAITING.pop(job, None)
        return self.answer("ok", 202)

    def answer(self, value: object, status: int = 200) -> None:
        page = isinstance(value, str)
        body = (value if page else json.dumps(value)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html" if page and status == 200 else "text/plain")
        if not page or status == 202:
            body = json.dumps(value).encode()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def work() -> None:
    while True:
        try:
            jobs = ask("/take")
            # It works in batches and mostly waits, so a kill nearly always lands in a batch.
            time.sleep(0.4 if jobs else 0)
            for job in jobs:
                ask("/done", {"id": job})
            time.sleep(0.4 if jobs else 0)  # stopped here, handled jobs come back
            for job in jobs:
                ask("/forget", {"id": job})
        except OSError:
            pass
        time.sleep(0.05)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128


if Desk.role == "worker":
    work()
else:
    Server(("", 9000 if Desk.role == "queue" else 8000), Desk).serve_forever()
