import asyncio
import logging
import re
import socket
import struct
import sys
from contextlib import suppress

import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus

from conftest import PROXY_HEADERS, client, close_code, eventually, http_get, raw_ws, unused_port

MARK = "s3cr3t-marker-9f2c"
FAST_PINGS = {"RELAY_PING_INTERVAL": "0.2", "RELAY_PING_TIMEOUT": "0.2"}
CONNECT = re.compile(r"^\[relay\] connect id=(\d+) ")
DISCONNECT = re.compile(
    r"^\[relay\] disconnect id=(\d+) client=\S+ duration=\d+\.\ds "
    r"bytes_in=\d+ bytes_out=\d+ reason=(.+)$"
)


def from_(addr: str) -> dict[str, str]:
    return {**PROXY_HEADERS, "X-Forwarded-For": addr}


def ids(lines, pattern) -> list[str]:
    return [m[1] for line in lines if (m := pattern.match(line))]


def reasons(lines) -> list[str]:
    return [m[2] for line in lines if (m := DISCONNECT.match(line))]


async def until_closed(ws) -> None:
    with suppress(ConnectionClosed):
        async with asyncio.timeout(3):
            await ws.recv()


async def test_connect_line(game, make_relay, lines):
    relay = await make_relay()
    headers = {**PROXY_HEADERS, "Origin": "https://client.example"}
    async with client(relay, headers=headers, subprotocols=["telnet"]):
        await game.next_conn()
    pattern = (
        r"^\[relay\] connect id=\d+ client=203\.0\.113\.7 tls=yes "
        r"origin='https://client\.example' subprotocol=telnet$"
    )
    assert any(re.match(pattern, line) for line in lines), lines


async def test_connect_line_without_origin_or_subprotocol(game, make_relay, lines):
    relay = await make_relay()
    async with client(relay):
        await game.next_conn()
    [line] = [x for x in lines if CONNECT.match(x)]
    assert line.endswith(" origin=- subprotocol=-")


async def test_disconnect_line_counts_bytes(game, make_relay, lines):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(b"12345")
        await conn.wait_received(5)
        await conn.send(b"1234567")
        assert await ws.recv() == b"1234567"
    await eventually(lambda: ids(lines, DISCONNECT))
    [conn_id] = ids(lines, CONNECT)
    pattern = (
        rf"^\[relay\] disconnect id={conn_id} client=203\.0\.113\.7 duration=\d+\.\ds "
        r"bytes_in=5 bytes_out=7 reason=client-closed$"
    )
    assert any(re.match(pattern, line) for line in lines), lines


async def _game_closed(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await conn.close()
        await until_closed(ws)


async def _game_unreachable(game, make_relay):
    relay = await make_relay(RELAY_GAME=f"127.0.0.1:{unused_port()}")
    async with client(relay) as ws:
        await until_closed(ws)


async def _ping_timeout(game, make_relay):
    relay = await make_relay(**FAST_PINGS)
    _, writer = await raw_ws(relay)
    await game.next_conn()
    await eventually(lambda: relay.active == 0, timeout=3)
    writer.close()


async def _message_too_big(game, make_relay):
    relay = await make_relay(RELAY_MAX_MESSAGE_BYTES="10")
    async with client(relay) as ws:
        await game.next_conn()
        await ws.send(b"x" * 11)
        await until_closed(ws)


async def _game_held_open(game, make_relay):
    game.close_on_eof = False
    relay = await make_relay(RELAY_PING_TIMEOUT="0.5")
    async with client(relay):
        await game.next_conn()
    await eventually(lambda: relay.active == 0, timeout=3)


async def test_game_reset_after_the_client_leaves_is_game_closed(game, make_relay, lines):
    # Not game-held-open: the game ended the connection itself, well within
    # RELAY_PING_TIMEOUT. A reset from the game counts as game-closed.
    game.close_on_eof = False
    relay = await make_relay()
    async with client(relay):
        conn = await game.next_conn()
    await asyncio.wait_for(conn.closed.wait(), 2)  # the game saw end-of-file
    sock = conn.writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    conn.writer.close()  # with linger 0, a reset
    await eventually(lambda: reasons(lines), timeout=3)
    assert reasons(lines) == ["game-closed"], lines


async def _cap_total(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS="1")
    async with client(relay):
        await game.next_conn()
        async with client(relay, headers=from_("192.0.2.9")) as second:
            await until_closed(second)


async def _cap_address(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS_PER_ADDRESS="1")
    async with client(relay):
        await game.next_conn()
        async with client(relay) as second:
            await until_closed(second)


async def _shutdown(game, make_relay):
    relay = await make_relay()
    ws = await client(relay)
    await game.next_conn()
    await relay.close()
    await until_closed(ws)


SCENARIOS = {
    "game-closed": _game_closed,
    "game-unreachable": _game_unreachable,
    "ping-timeout": _ping_timeout,
    "message-too-big": _message_too_big,
    "game-held-open": _game_held_open,
    "cap-total": _cap_total,
    "cap-address": _cap_address,
    "shutdown": _shutdown,
}


async def run_scenario(name, game, make_relay, lines) -> None:
    await SCENARIOS[name](game, make_relay)
    await eventually(lambda: len(ids(lines, DISCONNECT)) >= len(ids(lines, CONNECT)) > 0)


@pytest.mark.parametrize("name", SCENARIOS)
async def test_reason(name, game, make_relay, lines):
    await run_scenario(name, game, make_relay, lines)
    assert name in reasons(lines), lines


@pytest.mark.parametrize("name", ["shutdown", "message-too-big", "ping-timeout"])
async def test_a_game_held_open_does_not_hide_why_the_connection_ended(
    name, game, make_relay, lines
):
    game.close_on_eof = False

    def short_grace(**env):
        return make_relay(**{"RELAY_PING_TIMEOUT": "0.5", **env})

    await run_scenario(name, game, short_grace, lines)
    assert reasons(lines) == [name], lines


@pytest.mark.parametrize("name", SCENARIOS)
async def test_one_connect_and_one_disconnect_per_handshake(name, game, make_relay, lines):
    await run_scenario(name, game, make_relay, lines)
    connects, disconnects = ids(lines, CONNECT), ids(lines, DISCONNECT)
    assert len(set(connects)) == len(connects)
    assert sorted(connects) == sorted(disconnects), lines


async def test_hostile_origin_is_contained(game, make_relay, lines):
    relay = await make_relay()
    origin = "https://a'b \"c" + "x" * 300
    async with client(relay, headers={**PROXY_HEADERS, "Origin": origin}):
        await game.next_conn()
    [line] = [x for x in lines if CONNECT.match(x)]
    assert "\n" not in line
    field = line.split(" origin=", 1)[1].rsplit(" subprotocol=", 1)[0]
    assert field.startswith(("'", '"')) and len(field) <= 210


async def test_nothing_secret_is_logged(game, make_relay, lines, capfd):
    relay = await make_relay()
    async with client(relay, path=f"/{MARK}?token={MARK}") as ws:
        conn = await game.next_conn()
        await ws.send(MARK.encode())
        await conn.wait_received(len(MARK))
        await conn.send(MARK.encode())
        assert await ws.recv() == MARK.encode()
    with pytest.raises(InvalidStatus):
        async with client(relay, path=f"/{MARK}?token={MARK}", headers={}):
            pass
    await http_get(relay.port, f"/x?token={MARK}")
    await http_get(relay.port, f"/healthz?{MARK}")
    reader, writer = await asyncio.open_connection("127.0.0.1", relay.port)
    writer.write(f"GARBAGE {MARK} \x01\r\n\r\n".encode())
    await writer.drain()
    await reader.read()
    writer.close()
    await eventually(lambda: ids(lines, DISCONNECT))
    captured = capfd.readouterr()
    assert MARK not in "\n".join(lines)
    assert MARK not in captured.out + captured.err


async def test_library_logging_stays_off(game, make_relay, capfd):
    root = logging.getLogger()
    handler = logging.StreamHandler(sys.stderr)
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        relay = await make_relay()
        async with client(relay) as ws:
            conn = await game.next_conn()
            await ws.send(MARK.encode())
            await conn.wait_received(len(MARK))
            await conn.send(MARK.encode())
            await ws.recv()
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    captured = capfd.readouterr()
    assert MARK not in captured.out + captured.err
    assert "websockets" not in captured.out + captured.err


async def test_library_errors_are_reported_without_detail(game, make_relay, lines, monkeypatch):
    from mudrelay import address

    def broken(*args, **kwargs):
        raise RuntimeError(MARK)

    monkeypatch.setattr(address, "resolve", broken)
    relay = await make_relay()
    with pytest.raises(InvalidStatus):
        async with client(relay, path=f"/{MARK}"):
            pass
    [line] = [x for x in lines if x.startswith("[relay] library error:")]
    assert re.match(
        r"^\[relay\] library error: process_request failed \(RuntimeError at \S+:\d+\)$", line
    ), line
    assert MARK not in "\n".join(lines)


async def test_relay_initiated_protocol_close_is_an_error(game, make_relay, lines):
    relay = await make_relay()
    reader, writer = await raw_ws(relay)
    await game.next_conn()
    # A client frame without a mask breaks the protocol: the library closes with 1002.
    writer.write(b"\x82\x01x")
    await writer.drain()
    assert close_code(await reader.read(64)) == 1002
    writer.close()
    await eventually(lambda: reasons(lines))
    assert reasons(lines) == ["error (close 1002)"]


@pytest.mark.parametrize("code,why", [(1009, "x"), (1011, "keepalive ping timeout")])
async def test_client_close_code_is_not_the_relays_reason(game, make_relay, lines, code, why):
    relay = await make_relay()
    async with client(relay) as ws:
        await game.next_conn()
        await ws.close(code, why)
    await eventually(lambda: reasons(lines))
    assert reasons(lines) == ["client-closed"]


async def test_error_releases_the_slot_and_is_logged(game, make_relay, lines, monkeypatch):
    from mudrelay import handoff

    def broken(*args):
        raise RuntimeError

    monkeypatch.setattr(handoff, "proxy_v1", broken)
    relay = await make_relay(RELAY_MAX_CONNECTIONS="1")
    async with client(relay) as ws:
        await game.next_conn()
        await until_closed(ws)
    await eventually(lambda: reasons(lines))
    assert reasons(lines) == ["error (RuntimeError)"]
    monkeypatch.undo()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(b"hello")
        assert await conn.wait_received(5) == b"hello"


async def test_a_failing_log_does_not_leave_the_connection_counted(game):
    from mudrelay import config, server

    def log(line: str) -> None:
        if line.startswith("[relay] connect"):
            raise BrokenPipeError

    relay = server.Relay(
        config.load({"RELAY_BIND": "127.0.0.1:0", "RELAY_GAME": f"127.0.0.1:{game.port}"}), log=log
    )
    await relay.start()
    try:
        async with client(relay) as ws:
            await until_closed(ws)
        await eventually(lambda: relay.active == 0)
    finally:
        await relay.close()
