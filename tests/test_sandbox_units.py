"""Sandbox pieces that run without Docker: the egress proxy, the copy, the config."""

import asyncio
import io
import tarfile
from pathlib import Path

import pytest
from pydantic import ValidationError

from factory.config import SandboxSpec
from factory.sandbox.base import is_excluded, workspace_tar
from factory.sandbox.docker import image_tag
from factory.sandbox.egress_proxy import BadRequest, EgressProxy, is_allowed, parse_request


@pytest.mark.parametrize(
    ("host", "rules", "expected"),
    [
        ("pypi.org", ["pypi.org"], True),
        ("PyPI.org.", ["pypi.org"], True),
        ("evil-pypi.org", ["pypi.org"], False),
        ("files.pythonhosted.org", ["*.pythonhosted.org"], True),
        ("pythonhosted.org", ["*.pythonhosted.org"], False),
        ("example.com", [], False),
    ],
)
def test_allowlist_matching(host, rules, expected):
    assert is_allowed(host, rules) is expected


@pytest.mark.parametrize(
    ("host", "port", "rules", "expected"),
    [
        ("pypi.org", 443, ["pypi.org"], True),
        ("pypi.org", 8080, ["pypi.org"], False),
        ("host.docker.internal", 4000, ["host.docker.internal:4000"], True),
        ("host.docker.internal", 443, ["host.docker.internal:4000"], False),
        ("api.example.com", 8443, ["*.example.com:8443"], True),
        ("other.org", 4000, ["host.docker.internal:4000"], False),
    ],
)
def test_allowlist_ports(host, port, rules, expected):
    assert is_allowed(host, rules, port) is expected


async def _upstream(seen: list[bytes]) -> asyncio.Server:
    """A server that records the first line it gets and answers 'pong'."""

    async def handle(reader, writer):
        seen.append(await reader.readline())
        writer.write(b"pong")
        await writer.drain()
        writer.close()

    return await asyncio.start_server(handle, "127.0.0.1", 0)


async def _ask(proxy_port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
    writer.write(request)
    await writer.drain()
    data = await asyncio.wait_for(reader.read(), 5)
    writer.close()
    return data


def _run_proxy(scenario, **proxy_kwargs):
    """Start an upstream and a proxy on localhost, then run `scenario` against them."""
    log, seen = [], []

    async def main():
        upstream = await _upstream(seen)
        up_port = upstream.sockets[0].getsockname()[1]
        proxy = EgressProxy(ports=[up_port], log=log.append, **proxy_kwargs)
        server = await proxy.serve("127.0.0.1", 0)
        try:
            return await scenario(server.sockets[0].getsockname()[1], up_port)
        finally:
            server.close()
            upstream.close()

    return asyncio.run(main()), log, seen


def test_connect_to_allowed_host_tunnels():
    async def scenario(port, up):
        return await _ask(port, f"CONNECT localhost:{up} HTTP/1.1\r\n\r\nping\n".encode())

    reply, log, seen = _run_proxy(scenario, allow=["localhost"], allow_private=True)
    assert reply.startswith(b"HTTP/1.1 200") and reply.endswith(b"pong")
    assert seen == [b"ping\n"]
    assert log[0]["allowed"] is True


def test_connect_to_other_host_is_refused():
    async def scenario(port, up):
        return await _ask(port, f"CONNECT localhost:{up} HTTP/1.1\r\n\r\n".encode())

    reply, log, seen = _run_proxy(scenario, allow=["pypi.org"], allow_private=True)
    assert reply.startswith(b"HTTP/1.1 403") and b"not in allowlist" in reply
    assert seen == [] and log[0]["allowed"] is False


def test_private_addresses_are_refused_by_default():
    async def scenario(port, up):
        return await _ask(port, f"CONNECT localhost:{up} HTTP/1.1\r\n\r\n".encode())

    reply, log, _ = _run_proxy(scenario, allow=["localhost"])
    assert reply.startswith(b"HTTP/1.1 403") and b"private address" in reply


def test_plain_http_is_forwarded_in_origin_form():
    async def scenario(port, up):
        request = f"GET http://localhost:{up}/simple/?q=1 HTTP/1.1\r\nHost: x\r\n\r\n"
        return await _ask(port, request.encode())

    reply, _, seen = _run_proxy(scenario, allow=["localhost"], allow_private=True)
    assert reply == b"pong"
    assert seen == [b"GET /simple/?q=1 HTTP/1.1\r\n"]


@pytest.mark.parametrize(
    "line",
    [
        "GET http://pypi.org:99999/ HTTP/1.1",  # port out of range
        "GET http://[pypi.org/ HTTP/1.1",  # broken IPv6 literal
        "GET https://pypi.org/ HTTP/1.1",  # only http:// or CONNECT
        "GET pypi.org",  # not three parts
    ],
)
def test_malformed_requests_are_bad_requests(line):
    with pytest.raises(BadRequest):
        parse_request(f"{line}\r\n\r\n".encode("latin-1"))


def test_connect_port_must_be_ascii_digits():
    _, host, port, _ = parse_request("CONNECT pypi.org:\u00b2 HTTP/1.1\r\n\r\n".encode("latin-1"))
    assert (host, port) == ("pypi.org:\u00b2", 443)  # never allowlisted


def test_invalid_host_name_does_not_resolve():
    proxy = EgressProxy(["*.pythonhosted.org"], log=lambda entry: None)
    allowed, reason, _ = asyncio.run(proxy.decide("a..pythonhosted.org", 443))
    assert (allowed, reason) == (False, "host did not resolve")


def test_base_image_override_changes_the_tag():
    default, other = SandboxSpec(), SandboxSpec(base_image="python:3.13-slim@sha256:" + "0" * 64)
    assert default.base_image is None
    assert image_tag(default) != image_tag(other)


def test_exclude_rules():
    rules = [".git", ".env.*", "/tasks"]
    assert is_excluded(Path(".git/config"), rules)
    assert is_excluded(Path("pkg/.env.local"), rules)
    assert is_excluded(Path("tasks/T01/solution/app.py"), rules)
    assert not is_excluded(Path("src/tasks/app.py"), rules)
    assert not is_excluded(Path("src/tasks.py"), rules)


def test_workspace_tar_leaves_out_secrets_and_hidden_tasks(tmp_path):
    for rel in ["app.py", "pkg/mod.py", ".env", ".git/config", "tasks/T01/test.py", ".venv/x"]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x")
    data = workspace_tar(tmp_path, [*SandboxSpec().exclude, "/tasks"])
    names = set(tarfile.open(fileobj=io.BytesIO(data)).getnames())
    assert names == {"app.py", "pkg", "pkg/mod.py"}


def test_sandbox_spec_defaults_deny_all_egress():
    spec = SandboxSpec()
    assert spec.allow_hosts == [] and spec.allow_private is False
    assert ".env" in spec.exclude and ".git" in spec.exclude


def test_sandbox_spec_rejects_bad_sizes():
    with pytest.raises(ValidationError):
        SandboxSpec(memory="lots")


def test_proxy_falls_back_to_the_next_address():
    # On some hosts localhost resolves to ::1 first while the server listens on IPv4.
    async def main():
        upstream = await _upstream([])
        port = upstream.sockets[0].getsockname()[1]
        try:
            conn = await EgressProxy([])._connect(["::1", "127.0.0.1"], port)
            assert conn is not None
            conn[1].close()
        finally:
            upstream.close()

    asyncio.run(main())
