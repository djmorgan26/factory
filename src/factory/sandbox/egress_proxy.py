"""Egress proxy for sandboxes: lets HTTP and HTTPS out only to allowlisted hosts.

The sandbox sits on a network with no route out, so this proxy is its only way to
reach anything. It runs in its own container from the sandbox image:

    python egress_proxy.py --allow pypi.org --allow "*.pythonhosted.org"

Standard library only. Each request is logged as one JSON line on stdout.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ipaddress
import json
import socket
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from urllib.parse import urlsplit

DEFAULT_PORTS = (80, 443)
HEADER_LIMIT = 64 * 1024
HEADER_TIMEOUT_S = 30


def _parse_rule(rule: str) -> tuple[str, int | None]:
    rule = rule.lower().rstrip(".")
    host, sep, port = rule.rpartition(":")
    if sep and host and port.isdigit():
        return host.rstrip("."), int(port)
    return rule, None


def is_allowed(
    host: str,
    rules: Iterable[str],
    port: int | None = None,
    default_ports: Iterable[int] = DEFAULT_PORTS,
) -> bool:
    """Rules are `host`, `*.example.com` (any subdomain) or either with `:port`.

    A rule without a port allows the default ports (80 and 443). With `port=None`,
    only the host is checked.
    """
    host = host.lower().rstrip(".")
    for rule in rules:
        rule_host, rule_port = _parse_rule(rule)
        if host != rule_host and not (rule_host.startswith("*.") and host.endswith(rule_host[1:])):
            continue
        if port is None or port == rule_port or (rule_port is None and port in default_ports):
            return True
    return False


def _split_host_port(target: str, default_port: int) -> tuple[str, int]:
    host, _, port = target.rpartition(":")
    # isascii: str.isdigit() also accepts digits like '²' that int() rejects.
    if not host or not (port.isascii() and port.isdigit() and len(port) <= 5):
        return target.strip("[]"), default_port
    return host.strip("[]"), int(port)


class BadRequest(ValueError):
    """The request head cannot be served; the message says why."""


def parse_request(head: bytes) -> tuple[str, str, int, bytes]:
    """Split a request head into (method, host, port, head to send upstream).

    CONNECT sends nothing upstream. Plain HTTP must use an absolute http:// URL, which
    is rewritten to a path for the upstream server. Raises BadRequest otherwise.
    """
    request_line, _, rest = head.partition(b"\r\n")
    parts = request_line.decode("latin-1").split()
    if len(parts) != 3:
        raise BadRequest("malformed request")
    method, target, version = parts
    if method == "CONNECT":
        host, port = _split_host_port(target, 443)
        return method, host, port, b""
    try:
        url = urlsplit(target)
        port = url.port or 80
    except ValueError:  # a bad port or a broken [IPv6] literal
        raise BadRequest("malformed URL") from None
    if url.scheme != "http" or not url.hostname:
        raise BadRequest("only http:// or CONNECT")
    path = (url.path or "/") + (f"?{url.query}" if url.query else "")
    return method, url.hostname, port, f"{method} {path} {version}\r\n".encode("latin-1") + rest


def _response(status: str, reason: str) -> bytes:
    body = f"blocked by factory egress policy: {reason}\n".encode()
    head = f"HTTP/1.1 {status}\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
    return head.encode() + b"Connection: close\r\n\r\n" + body


class EgressProxy:
    def __init__(
        self,
        allow: Sequence[str],
        *,
        allow_private: bool = False,
        ports: Iterable[int] = DEFAULT_PORTS,
        log: Callable[[dict], None] | None = None,
    ) -> None:
        self.allow = list(allow)
        self.allow_private = allow_private
        self.ports = set(ports)
        self.log = log or (lambda entry: print(json.dumps(entry), flush=True))

    async def decide(self, host: str, port: int) -> tuple[bool, str, list[str]]:
        """Return (allowed, reason, addresses to try in order).

        Connections go to the checked addresses, never to a second lookup, so DNS
        cannot change the answer between the check and the connection.
        """
        if not is_allowed(host, self.allow):
            return False, "host not in allowlist", []
        if not is_allowed(host, self.allow, port, self.ports):
            return False, f"port {port} not allowed", []
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
        except (OSError, ValueError):  # ValueError: not a valid name (empty or long label)
            return False, "host did not resolve", []
        addresses = list(dict.fromkeys(info[4][0] for info in infos))
        private = [a for a in addresses if not ipaddress.ip_address(a).is_global]
        if private and not self.allow_private:
            return False, "host resolves to a private address", []
        return True, "allowed", addresses

    async def _connect(
        self, addresses: list[str], port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
        for address in addresses:
            try:
                return await asyncio.open_connection(address, port)
            except OSError:
                continue
        return None

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEADER_TIMEOUT_S)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
            writer.close()
            return
        try:
            method, host, port, upstream_head = parse_request(head)
        except BadRequest as exc:
            writer.write(_response("400 Bad Request", str(exc)))
            await _close(writer)
            return

        allowed, reason, addresses = await self.decide(host, port)
        self.log(
            {
                "ts": round(time.time(), 3),
                "method": method,
                "host": host,
                "port": port,
                "allowed": allowed,
                "reason": reason,
            }
        )
        if not allowed:
            writer.write(_response("403 Forbidden", f"{host}: {reason}"))
            await _close(writer)
            return

        upstream = await self._connect(addresses, port)
        if upstream is None:
            writer.write(_response("502 Bad Gateway", f"{host}: connection failed"))
            await _close(writer)
            return
        up_reader, up_writer = upstream
        if method == "CONNECT":
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
        else:
            up_writer.write(upstream_head)
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))

    async def serve(self, host: str, port: int) -> asyncio.Server:
        return await asyncio.start_server(self.handle, host, port, limit=HEADER_LIMIT)


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        await _close(writer)


async def _close(writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(Exception):
        writer.close()
        await writer.wait_closed()


async def _main(args: argparse.Namespace) -> None:
    proxy = EgressProxy(args.allow, allow_private=args.allow_private)
    server = await proxy.serve(args.listen, args.port)
    proxy.log({"event": "listening", "port": args.port, "allow": args.allow})
    async with server:
        await server.serve_forever()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--listen", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=3128)
    parser.add_argument("--allow", action="append", default=[], metavar="HOST")
    parser.add_argument("--allow-private", action="store_true")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    main(sys.argv[1:])
