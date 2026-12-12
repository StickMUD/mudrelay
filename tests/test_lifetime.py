import asyncio
import hashlib
import os
import signal
import sys
import time
from types import SimpleNamespace

import pytest
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

from conftest import client, close_code, eventually, raw_ws, unused_port

MIB = 1024 * 1024
FAST_PINGS = {"RELAY_PING_INTERVAL": "0.2", "RELAY_PING_TIMEOUT": "0.2"}


async def _until_stalled(read_progress, quiet: float = 0.5) -> int:
    """Wait until ``read_progress()`` has not grown for ``quiet`` seconds; return it."""
    last = -1
    while (now := read_progress()) != last:
        last = now
        await asyncio.sleep(quiet)
    return now


async def test_game_close_delivers_everything_then_1000(game, make_relay):
    relay = await make_relay()
    payload = os.urandom(MIB)
    async with client(relay) as ws:
        conn = await game.next_conn()
        # A game reads the hand-off first. One that closes before it arrives
        # answers it with a reset, which throws away the output still queued
        # in the game's kernel.
        await eventually(lambda: conn.handoff is not None)
        await conn.send(payload)
        await conn.close()
        got = bytearray()
        with pytest.raises(ConnectionClosedOK):
            while True:
                got += await ws.recv()
        assert bytes(got) == payload
        assert ws.close_code == 1000


async def test_client_close_closes_game(game, make_relay):
    relay = await make_relay()
    async with client(relay):
        conn = await game.next_conn()
    await asyncio.wait_for(conn.closed.wait(), 2)


async def test_client_abort_closes_game(game, make_relay):
    relay = await make_relay()
    ws = await client(relay)
    conn = await game.next_conn()
    ws.transport.abort()
    await asyncio.wait_for(conn.closed.wait(), 2)


async def test_game_unreachable_is_1011(make_relay, lines):
    relay = await make_relay(RELAY_GAME=f"127.0.0.1:{unused_port()}")
    async with client(relay) as ws:
        with pytest.raises(ConnectionClosedError) as exc:
            await ws.recv()
    assert exc.value.rcvd.code == 1011
    assert exc.value.rcvd.reason == "game unreachable"
    assert any("game unreachable" in line for line in lines)


async def test_game_closes_right_after_accept(game, make_relay):
    game.close_on_accept = True
    relay = await make_relay()
    async with client(relay) as ws:
        with pytest.raises(ConnectionClosedOK):
            await ws.recv()
        assert ws.close_code == 1000
    await eventually(lambda: relay.active == 0)


async def test_client_leaves_right_after_handshake(game, make_relay):
    relay = await make_relay()
    ws = await client(relay)
    await ws.close()
    conn = await game.next_conn()
    await asyncio.wait_for(conn.closed.wait(), 2)
    await eventually(lambda: relay.active == 0)


async def test_ping_timeout_drops_client(game, make_relay):
    relay = await make_relay(**FAST_PINGS)
    reader, writer = await raw_ws(relay)
    conn = await game.next_conn()
    data = bytearray()
    async with asyncio.timeout(3):
        while chunk := await reader.read(4096):
            data += chunk
    writer.close()
    assert close_code(bytes(data)) == 1011
    await asyncio.wait_for(conn.closed.wait(), 2)


async def test_answering_client_survives_pings(game, make_relay):
    relay = await make_relay(**FAST_PINGS)
    async with client(relay) as ws:
        conn = await game.next_conn()
        await asyncio.sleep(1)
        assert ws.close_code is None
        await conn.send(b"still here")
        assert await ws.recv() == b"still here"


async def test_slow_game_stalls_client(game, make_relay):
    game.read = False
    relay = await make_relay()
    payload = os.urandom(64 * MIB)
    sent = 0
    async with client(relay) as ws:
        conn = await game.next_conn()

        async def flood():
            nonlocal sent
            for i in range(0, len(payload), 65536):
                await ws.send(payload[i : i + 65536])
                sent += 65536

        task = asyncio.create_task(flood())
        assert await _until_stalled(lambda: sent) <= 48 * MIB
        conn.resume()
        await task
        received = await conn.wait_received(len(payload), timeout=20)
    assert hashlib.sha256(received).digest() == hashlib.sha256(payload).digest()


async def test_slow_client_stalls_game(game, make_relay):
    relay = await make_relay()
    payload = os.urandom(64 * MIB)
    async with client(relay) as ws:
        conn = await game.next_conn()
        task = asyncio.create_task(conn.send(payload))
        assert await _until_stalled(lambda: conn.sent) <= 48 * MIB
        got = bytearray()
        async with asyncio.timeout(20):
            while len(got) < len(payload):
                got += await ws.recv()
        await task
    assert hashlib.sha256(got).digest() == hashlib.sha256(payload).digest()


async def test_client_leaves_while_game_is_stalled(game, make_relay):
    # While the relay is blocked writing to a stalled game it stops reading the
    # client's socket, so the client leaving is only noticed when a ping goes
    # unanswered (design: "Known interaction").
    game.read = False
    relay = await make_relay(RELAY_PING_INTERVAL="1", RELAY_PING_TIMEOUT="1")
    ws = await client(relay)
    conn = await game.next_conn()
    sent = 0

    async def flood():
        nonlocal sent
        while True:
            await ws.send(b"x" * 65536)
            sent += 1

    task = asyncio.create_task(flood())
    await _until_stalled(lambda: sent, quiet=0.2)
    assert ws.close_code is None
    ws.transport.abort()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await eventually(lambda: relay.active == 0, timeout=5)
    conn.resume()
    await asyncio.wait_for(conn.closed.wait(), 2)


async def _chatter(conn) -> None:
    """Send game output until the relay goes away."""
    try:
        while True:
            await conn.send(b"room output\r\n" * 4096)
    except (ConnectionError, OSError):
        pass


@pytest.mark.parametrize(
    "env",
    [FAST_PINGS, {"RELAY_PING_INTERVAL": "0", "RELAY_PING_TIMEOUT": "0.2"}],
    ids=["pings-on", "pings-off"],
)
async def test_client_that_stops_reading_is_dropped(game, make_relay, env):
    # The client vanished while the game keeps talking: the relay's buffer to
    # the client fills, and the library's ping and close both wait behind it.
    relay = await make_relay(**env)
    _, writer = await raw_ws(relay)
    conn = await game.next_conn()
    task = asyncio.create_task(_chatter(conn))
    try:
        await asyncio.wait_for(conn.closed.wait(), 3)
        await eventually(lambda: relay.active == 0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        writer.transport.abort()


async def test_client_close_delivers_everything(game, make_relay):
    relay = await make_relay(RELAY_MAX_MESSAGE_BYTES=str(8 * MIB))
    payload = os.urandom(8 * MIB)
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(payload)
    await asyncio.wait_for(conn.closed.wait(), 5)
    assert hashlib.sha256(conn.received).digest() == hashlib.sha256(payload).digest()


async def test_client_close_into_a_slow_game_delivers_everything(game, make_relay, monkeypatch):
    # drain() returns once the buffer is below its high-water mark, not empty:
    # with a high mark, what the client sent before leaving is still queued in
    # the relay when the client is gone.
    open_connection = asyncio.open_connection

    async def roomy(*args, **kwargs):
        reader, writer = await open_connection(*args, **kwargs)
        writer.transport.set_write_buffer_limits(high=32 * MIB)
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", roomy)
    game.read = False
    relay = await make_relay(RELAY_MAX_MESSAGE_BYTES=str(16 * MIB))
    payload = os.urandom(16 * MIB)
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(payload)
    await asyncio.sleep(0.3)
    conn.resume()
    await asyncio.wait_for(conn.closed.wait(), 5)
    assert hashlib.sha256(conn.received).digest() == hashlib.sha256(payload).digest()


async def test_client_close_into_a_busy_game_delivers_everything(game, make_relay):
    # A game nearly always has output in flight. The client's last messages
    # (its "quit") must still reach a game that is busy writing and has not
    # read them yet when the client leaves.
    game.read = False
    relay = await make_relay()
    payload = os.urandom(10 * 65536)
    # The relay cannot read the close frame while the game is not reading;
    # the client gives up on the closing handshake after a second.
    async with client(relay, close_timeout=1) as ws:
        conn = await game.next_conn()
        chatter = asyncio.create_task(_chatter(conn))
        for i in range(0, len(payload), 65536):
            await ws.send(payload[i : i + 65536])
        await asyncio.sleep(0.2)
    await asyncio.sleep(0.3)
    conn.resume()
    try:
        await asyncio.wait_for(conn.closed.wait(), 5)
    finally:
        chatter.cancel()
    assert len(conn.received) == len(payload)
    assert hashlib.sha256(conn.received).digest() == hashlib.sha256(payload).digest()


async def test_game_that_stays_open_after_the_client_leaves_is_let_go(game, make_relay, lines):
    # After the client's last byte the relay waits for the game to close, but
    # only for RELAY_PING_TIMEOUT: a game that ignores end-of-file and keeps
    # talking must not hold the connection open.
    game.close_on_eof = False
    relay = await make_relay(RELAY_PING_TIMEOUT="1")
    async with client(relay) as ws:
        conn = await game.next_conn()
        chatter = asyncio.create_task(_chatter(conn))
        await ws.send(b"quit\r\n")
        await conn.wait_received(6)
    try:
        await asyncio.wait_for(conn.closed.wait(), 2)  # the game saw end-of-file
        await eventually(lambda: relay.active == 0, timeout=3)
    finally:
        chatter.cancel()
    assert conn.received == b"quit\r\n"
    assert any("disconnect" in line and "reason=game-held-open" in line for line in lines)


async def test_shutdown_with_a_stopped_client_and_a_game_that_ignores_eof(game, make_relay):
    # The stop bound the deploy docs promise (2 x RELAY_PING_TIMEOUT + 5 s)
    # must hold when the client is not reading and the game never hangs up.
    game.close_on_eof = False
    relay = await make_relay(RELAY_PING_TIMEOUT="0.5")
    _, writer = await raw_ws(relay)
    conn = await game.next_conn()
    chatter = asyncio.create_task(_chatter(conn))
    await asyncio.sleep(0.5)
    started = time.monotonic()
    try:
        await asyncio.wait_for(relay.close(), 3)
        assert time.monotonic() - started < 2 * 0.5 + 0.5
        assert relay.active == 0
    finally:
        chatter.cancel()
        await asyncio.gather(chatter, return_exceptions=True)
        writer.transport.abort()


async def test_close_sends_1001(game, make_relay):
    relay = await make_relay()
    first = await client(relay)
    second = await client(relay)
    conns = [await game.next_conn(), await game.next_conn()]
    await relay.close()
    for ws in (first, second):
        with pytest.raises(ConnectionClosedOK):
            await ws.recv()
        assert ws.close_code == 1001
    for conn in conns:
        await asyncio.wait_for(conn.closed.wait(), 2)
    assert relay.active == 0


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
async def test_sigterm_closes_cleanly(game, spawn_relay, sig):
    proc, port = await spawn_relay(
        {"RELAY_BIND": "127.0.0.1:0", "RELAY_GAME": f"127.0.0.1:{game.port}"}
    )

    class _Port:
        pass

    target = _Port()
    target.port = port
    async with client(target) as ws:
        await game.next_conn()
        proc.send_signal(sig)
        with pytest.raises(ConnectionClosedOK):
            await ws.recv()
        assert ws.close_code == 1001
    assert await asyncio.wait_for(proc.wait(), 5) == 0


_SIGTERM_AROUND_START = """
import os, signal, sys
from mudrelay import cli, server

start = server.Relay.start

async def start_with_sigterm(self):
    if sys.argv[1] == "during":
        os.kill(os.getpid(), signal.SIGTERM)
    await start(self)
    if sys.argv[1] == "at-ready-line":  # as a supervisor reading the line would
        os.kill(os.getpid(), signal.SIGTERM)

server.Relay.start = start_with_sigterm
sys.exit(cli.main(["serve"]))
"""


@pytest.mark.parametrize("when", ["at-ready-line", "during"])
async def test_sigterm_around_start_closes_cleanly(game, when):
    env = {k: v for k, v in os.environ.items() if not k.startswith("RELAY_")}
    env.update(RELAY_BIND="127.0.0.1:0", RELAY_GAME=f"127.0.0.1:{game.port}")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _SIGTERM_AROUND_START, when,
        env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 10)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert proc.returncode == 0, out.decode()
    assert "listening on" in out.decode()


async def test_sigterm_with_a_client_that_stops_reading(game, spawn_relay):
    # Pings stay at the 30 s default, so only the shutdown bound can end this.
    proc, port = await spawn_relay(
        {
            "RELAY_BIND": "127.0.0.1:0",
            "RELAY_GAME": f"127.0.0.1:{game.port}",
            "RELAY_PING_TIMEOUT": "0.5",
        }
    )
    _, writer = await raw_ws(SimpleNamespace(port=port))
    conn = await game.next_conn()
    task = asyncio.create_task(_chatter(conn))
    try:
        await _until_stalled(lambda: conn.sent, quiet=0.2)
        proc.send_signal(signal.SIGTERM)
        assert await asyncio.wait_for(proc.wait(), 5) == 0
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        writer.transport.abort()
