"""What the browser, gRPC, WebSocket and queue probes add, checked without a cluster."""

import base64
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from factory.config import ConfigError, ProbeSpec, ReadinessSpec
from factory.readiness import runner
from factory.readiness.runner import fill, read_files, with_browsers

SPEC = ReadinessSpec(port=80, probes=[ProbeSpec(use="steady-load")])


def line(name, data=b"picture"):
    given = {"name": name, "base64": base64.b64encode(data).decode()}
    return "factory-file " + json.dumps(given)


def test_files_travel_in_the_log_and_leave_it_readable():
    files, log = read_files("\n".join(["before", line("shot.png"), "after"]))
    assert files == {"shot.png": b"picture"} and log == "before\nafter"


@pytest.mark.parametrize(
    "bad",
    [
        line("../../escape.png"),
        line("/etc/passwd"),
        line(".hidden"),
        line(""),
        line("a\nb"),
        "factory-file {cut",
        'factory-file {"name": "x.png", "base64": "%%"}',
        'factory-file {"name": 5, "base64": ""}',
        "factory-file []",
    ],
)
def test_a_file_with_a_bad_name_or_content_is_never_written(bad):
    """The app under test can influence what a probe prints."""
    files, log = read_files(bad)
    assert files == {} and log == "a file in the log could not be read"


def test_a_fault_can_name_the_workload_a_setting_gives():
    known = {"WORKER": "{app}", "app": "shop"}
    assert fill("deployment/{WORKER}", known) == "deployment/shop"
    assert fill("deployment/{app}", {**known, "app": "x"}) == "deployment/x"
    assert fill('{"spec": {OTHER}}', known) == '{"spec": {OTHER}}'


def test_all_browser_probes_share_one_image(tmp_path, monkeypatch):
    (tmp_path / "web" / "node_modules").mkdir(parents=True)
    (tmp_path / "web" / "a.spec.ts").write_text("test")
    seen = []

    def build(folder, name, given):
        files = {p.relative_to(folder).as_posix() for p in runner.Path(folder).rglob("*")}
        seen.append((given, files))
        return f"factory-{name}:abc"

    monkeypatch.setattr(runner, "docker_build", build)
    monkeypatch.setattr(runner, "fetch", lambda *_: None)
    probes = [
        ProbeSpec(use="browser-journeys", tests="web"),
        ProbeSpec(use="accessible-pages"),
        ProbeSpec(use="steady-load"),
    ]
    ready = with_browsers(tmp_path, SPEC, probes)
    assert set(ready) == {"browser-journeys", "accessible-pages"} and len(seen) == 1
    given, files = seen[0]
    assert "tests/browser-journeys/a.spec.ts" in files and "run.mjs" in files
    assert "tests/browser-journeys/node_modules" not in files
    assert given["PLAYWRIGHT"] in given["BASE_IMAGE"], "the browsers and the library must match"
    assert ready["browser-journeys"].env["TESTS"] == "/probe/tests/browser-journeys"
    missing = [ProbeSpec(use="browser-journeys", tests="nowhere")]
    with pytest.raises(ConfigError, match="there is no folder nowhere"):
        with_browsers(tmp_path, SPEC, missing)


def test_sabotage_that_needs_http_is_refused_on_a_plain_connection():
    with pytest.raises(ValueError, match="on a plain connection `sabotage` can be errors"):
        ProbeSpec(use="grpc-load", sabotage="shared")
    with pytest.raises(ValueError, match="tests"):
        ProbeSpec(use="browser-journeys")


class Queue(BaseHTTPRequestHandler):
    """Handles each job once, except those a test tells it to lose, repeat or refuse."""

    treat: dict[int, str] = {}
    handled: list[str] = []
    count = 0

    def do_POST(self):
        job = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["id"]
        how = self.treat.get(Queue.count, "")
        Queue.count += 1
        Queue.handled += {"": [job], "lose": [], "twice": [job, job], "refuse": []}[how]
        self.answer(503 if how == "refuse" else 202, b"")

    def do_GET(self):
        self.answer(200, json.dumps(Queue.handled).encode())

    def answer(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.mark.parametrize(
    ("treat", "repeat_ok", "code", "words"),
    [
        ({}, "false", 0, '"lost": 0'),
        ({3: "lose"}, "false", 1, "1 of 40 accepted jobs were lost"),
        ({3: "lose"}, "true", 1, "1 of 40 accepted jobs were lost"),
        ({5: "twice"}, "false", 1, "1 jobs were handled more than once"),
        ({5: "twice"}, "true", 0, '"handled_twice": 1'),
        ({7: "refuse"}, "false", 0, '"refused": 1'),
        (dict.fromkeys(range(9), "refuse"), "false", 1, "9 jobs were refused"),
        (dict.fromkeys(range(40), "refuse"), "false", 1, "no job was accepted"),
    ],
)
def test_the_queue_probe_counts_every_job(treat, repeat_ok, code, words):
    Queue.treat, Queue.handled, Queue.count = treat, [], 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), Queue)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {
        **os.environ, "TARGET_URL": f"http://127.0.0.1:{server.server_port}",
        "SEND_PATH": "/jobs", "SEND_BODY": '{"id": "{id}"}', "SEEN_PATH": "/handled",
        "RATE": "200", "DURATION_S": "0.2", "SETTLE_S": "0.5", "MAY_REPEAT": repeat_ok,
        "NO_PROXY": "*", "no_proxy": "*",
    }  # fmt: skip
    script = runner.OUR_FILES_DIR / "work.py"
    done = subprocess.run([sys.executable, script], env=env, capture_output=True, text=True)
    server.shutdown()
    assert done.returncode == code and words in done.stdout, done.stdout + done.stderr
