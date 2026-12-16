"""Sandbox conformance: what every provider must guarantee. Runs against real Docker.

These prove issue #5: a fresh copy that leaves the host untouched, no credentials
inside, egress only to allowlisted hosts, and resource caps.
"""

import hashlib
import json
import os
import subprocess

import pytest
from conftest import PRACTICE_APP

from factory.config import SandboxSpec, load_config
from factory.sandbox import open_sandbox

pytestmark = pytest.mark.docker

FAKE_SECRET = "FACTORY_FAKE_SECRET"


def tree_digest(root) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.fixture
def project(tmp_path):
    """A small project holding things that must never reach a sandbox."""
    files = {
        "app.py": "print('hi')\n",
        ".env": "API_KEY=do-not-leak\n",
        ".git/config": "[remote]\n  url = https://token@example.com/repo\n",
        "tasks/T01/tests/test_hidden.py": "assert True\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


@pytest.fixture
def sandbox(project, monkeypatch):
    monkeypatch.setenv(FAKE_SECRET, "do-not-leak")
    with open_sandbox(project, SandboxSpec(), exclude=["/tasks"]) as sb:
        yield sb


def test_changes_stay_inside_and_show_in_the_diff(project):
    before = tree_digest(project)
    with open_sandbox(project, SandboxSpec()) as sb:
        assert sb.exec(["sh", "-c", "echo changed > app.py"]).ok
        assert sb.exec(["sh", "-c", "echo new > added.txt"]).ok
        diff = sb.diff()
    assert "+changed" in diff and "added.txt" in diff
    assert tree_digest(project) == before


def test_secrets_and_hidden_files_are_not_copied(sandbox):
    listing = sandbox.exec(["sh", "-c", "find . -path ./.git -prune -o -print"]).output.split()
    assert sorted(listing) == [".", "./app.py"]
    history = sandbox.exec(["git", "log", "--format=%s"]).output.split()
    assert history == ["baseline"], "host git history must not be copied"


def test_no_host_credentials_or_privileges(sandbox):
    env = sandbox.exec(["env"]).output
    assert FAKE_SECRET not in env and "do-not-leak" not in env
    assert sandbox.exec(["id", "-u"]).output.strip() != "0"
    assert not sandbox.exec(["test", "-e", "/var/run/docker.sock"]).ok
    mounts = sandbox.exec(["cat", "/proc/mounts"]).output
    assert os.path.expanduser("~") not in mounts
    assert not sandbox.exec(["touch", "/etc/probe"]).ok, "root filesystem must be read-only"


def test_no_egress_without_an_allowlist(sandbox):
    direct = "import socket; socket.create_connection(('1.1.1.1', 443), timeout=5)"
    assert not sandbox.exec(["python", "-c", direct]).ok, "direct connections must fail"
    via_proxy = "import urllib.request as u; u.urlopen('https://pypi.org', timeout=10)"
    result = sandbox.exec(["python", "-c", via_proxy])
    assert not result.ok and "403" in result.output
    assert [e["host"] for e in sandbox.egress_log() if not e["allowed"]] == ["pypi.org"]


def test_resource_caps_are_applied(sandbox):
    raw = subprocess.run(
        ["docker", "inspect", sandbox.name], capture_output=True, text=True, check=True
    ).stdout
    host = json.loads(raw)[0]["HostConfig"]
    spec = SandboxSpec()
    assert host["NanoCpus"] == int(spec.cpus * 1e9)
    assert host["Memory"] == 2 * 1024**3
    assert host["PidsLimit"] == spec.pids
    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges" in host["SecurityOpt"]


def test_commands_are_stopped_at_their_timeout(sandbox):
    result = sandbox.exec(["sleep", "60"], timeout_s=1)
    assert result.timed_out and result.duration_s < 15


def test_sandbox_is_removed_on_exit(project):
    with open_sandbox(project, SandboxSpec()) as sb:
        name = sb.name
    left = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"name={name}"], capture_output=True, text=True
    ).stdout
    assert left.strip() == ""


def test_practice_app_checks_pass_with_only_its_allowlist():
    config = load_config(PRACTICE_APP)
    with open_sandbox(PRACTICE_APP, config.sandbox, exclude=["/tasks"]) as sb:
        for check in config.checks:
            result = sb.exec(check.run)
            assert result.ok, f"{check.name} failed in the sandbox:\n{result.output}"
        hosts = {e["host"] for e in sb.egress_log()}
    assert hosts <= set(config.sandbox.allow_hosts)


def test_cli_runs_a_command_without_hidden_tasks(capfd):
    from factory.cli import main

    assert main(["sandbox", "run", "--root", str(PRACTICE_APP), "--", "ls"]) == 0
    listing = capfd.readouterr().out.split()
    assert "shop" in listing and "tasks" not in listing
