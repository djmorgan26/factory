"""Fuzz the egress proxy with whatever a sandboxed process might send it.

Each input is a raw client request, served by the real request handler. DNS and
upstream connections are faked, so nothing leaves the machine. The handler must never
raise, must always close the client, and must connect only to allowlisted hosts on
allowed ports at addresses its policy accepts.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import socket
import sys
import zlib

try:
    import atheris
except ImportError:  # tests/test_fuzz.py replays the corpus without atheris
    atheris = None

with atheris.instrument_imports(include=["factory"]) if atheris else contextlib.nullcontext():
    from factory.sandbox.egress_proxy import HEADER_LIMIT, EgressProxy, is_allowed

ALLOW = ["pypi.org", "*.pythonhosted.org", "10.0.0.1"]
# Names resolve to one of these, picked by a stable hash, so both policy paths are hit.
FAKE_ADDRESSES = ["93.184.216.34", "2606:2800:220:1::1", "10.0.0.1", "127.0.0.1"]


async def _resolve(host: str, port: int, *, type: int = 0, **_: object) -> list:
    try:  # real validation of the name (IDNA, NUL bytes), but no DNS lookup
        return socket.getaddrinfo(host, port, type=type, flags=socket.AI_NUMERICHOST)
    except socket.gaierror:
        pass
    address = FAKE_ADDRESSES[zlib.crc32(host.encode("utf-8", "surrogatepass")) % 4]
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    return [(family, socket.SOCK_STREAM, 6, "", (address, port))]


class _Writer:
    def __init__(self) -> None:
        self.data = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        assert not self.closed, "wrote after close"
        self.data += data

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        pass


class _Proxy(EgressProxy):
    def __init__(self, allow_private: bool) -> None:
        self.entries: list[dict] = []
        super().__init__(ALLOW, allow_private=allow_private, log=self.entries.append)
        self.connected: tuple[list[str], int] | None = None
        self.upstream = _Writer()

    async def _connect(self, addresses: list[str], port: int):  # type: ignore[override]
        self.connected = (addresses, port)
        reader = asyncio.StreamReader()
        reader.feed_data(b"HTTP/1.1 204 No Content\r\n\r\n")
        reader.feed_eof()
        return reader, self.upstream


async def _serve(data: bytes, allow_private: bool) -> None:
    proxy = _Proxy(allow_private)
    reader = asyncio.StreamReader(limit=HEADER_LIMIT)
    reader.feed_data(data)
    reader.feed_eof()
    client = _Writer()
    await asyncio.wait_for(proxy.handle(reader, client), 5)

    assert client.closed, "client connection left open"
    complete = b"\r\n\r\n" in data and len(data) < HEADER_LIMIT
    if complete:
        assert client.data.startswith(b"HTTP/1.1 "), "complete request got no response"
    if proxy.connected is None:
        return
    addresses, port = proxy.connected
    (entry,) = proxy.entries
    assert entry["allowed"], "connected after a refusal"
    assert is_allowed(entry["host"], ALLOW) and port in proxy.ports and port == entry["port"]
    if not allow_private:
        assert all(ipaddress.ip_address(a).is_global for a in addresses), addresses
    if entry["method"] != "CONNECT":
        assert proxy.upstream.data.startswith(f"{entry['method']} /".encode("latin-1"))


_loop: asyncio.AbstractEventLoop | None = None


def test_one_input(data: bytes) -> None:
    global _loop
    if _loop is None:
        _loop = asyncio.new_event_loop()
        _loop.getaddrinfo = _resolve  # type: ignore[method-assign]
    for allow_private in (False, True):
        _loop.run_until_complete(_serve(data, allow_private))


def main() -> None:
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
