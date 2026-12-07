"""Shared fixtures: a stub game, relays started in-process or as a subprocess."""

from __future__ import annotations

import asyncio
import base64
import os
import socket
import sys

import pytest
from websockets.asyncio.client import connect

from stubgame import StubGame

# What a single TLS-terminating reverse proxy on this host sends for a client
# at 203.0.113.7 that sent no X-Forwarded-For of its own.
PROXY_HEADERS = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"}


def client(relay, path: str = "/", headers=None, **kw):
    """A WebSocket client connection to ``relay`` (use with ``async with``).

    The test client is a loopback peer, so it plays the reverse proxy: it sends
    ``PROXY_HEADERS`` unless given other headers. Pass ``headers={}`` for none.
    """
    if headers is None:
        headers = PROXY_HEADERS
    return connect(
        f"ws://127.0.0.1:{relay.port}{path}",
        additional_headers=headers,
        compression=None,
        **kw,
    )


async def raw_ws(relay, headers=None):
    """Complete a WebSocket handshake by hand and return the raw streams.

    Nothing on the other end answers pings or close frames: tests use it to
    play a client that has stopped responding.
    """
    headers = PROXY_HEADERS if headers is None else headers
    reader, writer = await asyncio.open_connection("127.0.0.1", relay.port)
    key = base64.b64encode(os.urandom(16)).decode()
    extra = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
    writer.write(
        (
            "GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n{extra}\r\n"
        ).encode()
    )
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 101"), head
    return reader, writer


def close_code(data: bytes) -> int | None:
    """The code in the last close frame among unmasked server frames, or None."""
    code, i = None, 0
    while i + 2 <= len(data):
        opcode, length = data[i] & 0x0F, data[i + 1] & 0x7F
        i += 2
        if length == 126:
            length, i = int.from_bytes(data[i : i + 2], "big"), i + 2
        elif length == 127:
            length, i = int.from_bytes(data[i : i + 8], "big"), i + 8
        payload, i = data[i : i + length], i + length
        if opcode == 0x8 and len(payload) >= 2:
            code = int.from_bytes(payload[:2], "big")
    return code


async def eventually(predicate, timeout: float = 2.0) -> None:
    """Wait until ``predicate()`` is true, failing the test after ``timeout``."""
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


def unused_port() -> int:
    """A loopback port nothing is listening on (at the moment of the call)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def http_get(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    """A plain HTTP/1.1 GET without an upgrade: status, headers, body."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, body = raw.partition(b"\r\n\r\n")
    status_line, *header_lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for line in header_lines:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return int(status_line.split()[1]), headers, body


@pytest.fixture
async def game():
    g = StubGame()
    await g.start()
    yield g
    await g.close()


@pytest.fixture
async def decoy():
    g = StubGame()
    await g.start()
    yield g
    await g.close()


@pytest.fixture
def lines() -> list[str]:
    return []


@pytest.fixture
async def make_relay(game, lines):
    from mudrelay import config, server

    relays = []

    async def factory(**env):
        base = {"RELAY_BIND": "127.0.0.1:0", "RELAY_GAME": f"127.0.0.1:{game.port}"}
        relay = server.Relay(config.load({**base, **env}), log=lines.append)
        await relay.start()
        relays.append(relay)
        return relay

    yield factory
    for relay in relays:
        await relay.close()


@pytest.fixture
async def spawn_relay():
    procs = []

    async def factory(env: dict[str, str], args: tuple[str, ...] = ()):
        full_env = {k: v for k, v in os.environ.items() if not k.startswith("RELAY_")}
        full_env.update(env)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "mudrelay.cli", "serve", *args,
            env=full_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        procs.append(proc)
        async with asyncio.timeout(10):
            while True:
                line = (await proc.stdout.readline()).decode()
                if not line:
                    raise AssertionError("relay exited before listening")
                if "listening on" in line:
                    return proc, int(line.rsplit(":", 1)[1])

    yield factory
    for proc in procs:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
