import asyncio
import json
import os

import pytest
from websockets.exceptions import ConnectionClosed

from conftest import PROXY_HEADERS, client, eventually, http_get

ALL = bytes(range(256))
IAC_RUN = b"\xff\xff\xff\xfa\xc9Core.Hello {}\xff\xf0\xff\xfb\x18\xff\xff"


async def _recv_until(ws, n: int) -> list:
    """Receive messages until at least ``n`` bytes have arrived."""
    messages, total = [], 0
    while total < n:
        m = await ws.recv()
        messages.append(m)
        total += len(m)
    return messages


async def test_game_to_client_every_byte(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await conn.send(ALL)
        messages = await _recv_until(ws, len(ALL))
    assert all(isinstance(m, bytes) for m in messages)
    assert b"".join(messages) == ALL


async def test_client_to_game_every_byte(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(ALL)
        assert await conn.wait_received(256) == ALL


async def test_iac_run_split_across_game_chunks(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        for i in range(len(IAC_RUN)):
            await conn.send(IAC_RUN[i : i + 1])
        messages = await _recv_until(ws, len(IAC_RUN))
    assert b"".join(messages) == IAC_RUN


async def test_iac_run_split_across_client_frames(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        for i in range(1, len(IAC_RUN)):
            await ws.send(IAC_RUN[:i])
            await ws.send(IAC_RUN[i:])
        expected = IAC_RUN * (len(IAC_RUN) - 1)
        assert await conn.wait_received(len(expected)) == expected


async def test_text_frame_is_written_as_utf8(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send("héllo\r\n")
        expected = "héllo\r\n".encode()
        assert await conn.wait_received(len(expected)) == expected


async def test_empty_message_is_harmless(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(b"")
        await ws.send(b"x")
        assert await conn.wait_received(1) == b"x"


async def test_game_connection_opens_before_client_sends(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await conn.send(b"\xff\xfd\x18")
        assert await ws.recv() == b"\xff\xfd\x18"


@pytest.mark.parametrize(
    "path,header",
    [
        ("/127.0.0.1:{port}", None),
        ("/?host=127.0.0.1&port={port}", None),
        ("/ws?target=127.0.0.1:{port}", None),
        ("/", "Host"),
        ("/", "X-Forwarded-Host"),
        ("/", "X-Forwarded-Port"),
        ("/", "X-Destination"),
    ],
)
async def test_request_cannot_choose_destination(game, decoy, make_relay, path, header):
    relay = await make_relay()
    headers = dict(PROXY_HEADERS)
    if header == "X-Forwarded-Port":
        headers[header] = str(decoy.port)
    elif header is not None:
        headers[header] = f"127.0.0.1:{decoy.port}"
    async with client(relay, path=path.format(port=decoy.port), headers=headers) as ws:
        conn = await game.next_conn()
        await ws.send(b"here")
        assert await conn.wait_received(4) == b"here"
    assert decoy.connections == []


@pytest.mark.parametrize("path", ["/healthz", "/healthz?x=1"])
async def test_healthz(make_relay, path):
    relay = await make_relay()
    status, headers, body = await http_get(relay.port, path)
    assert status == 200
    assert headers["content-type"] == "application/json"
    assert json.loads(body) == {"ok": True}


async def test_other_plain_request_is_426(game, make_relay):
    relay = await make_relay()
    status, _, _ = await http_get(relay.port, "/other")
    assert status == 426
    assert game.connections == []


async def test_upgrade_on_healthz_is_relayed(game, make_relay):
    relay = await make_relay()
    async with client(relay, path="/healthz") as ws:
        conn = await game.next_conn()
        await conn.send(b"welcome")
        assert await ws.recv() == b"welcome"


async def test_start_logs_listening_and_warnings(make_relay, lines):
    relay = await make_relay(RELAY_GAME="192.0.2.5:4000")
    assert f"[relay] listening on 127.0.0.1:{relay.port}" in lines
    assert any(line.startswith("[relay] WARNING:") for line in lines)


async def test_game_close_ends_the_websocket(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await conn.close()
        with pytest.raises(ConnectionClosed):
            await ws.recv()


def _open_fds() -> int:
    return len(os.listdir("/dev/fd"))


async def test_client_leaving_a_stalled_game_releases_the_game_socket(game, make_relay, lines):
    game.read = False
    # The game gets the ping timeout to take what the client sent before leaving.
    relay = await make_relay(RELAY_PING_TIMEOUT="0.5", RELAY_MAX_MESSAGE_BYTES=str(16 * 1024 * 1024))
    before = _open_fds()
    ws = await client(relay)
    conn = await game.next_conn()
    # One message larger than the kernel buffers: the relay is left blocked
    # writing it to the game, with the rest still queued in the relay.
    await ws.send(b"x" * (16 * 1024 * 1024))
    await asyncio.sleep(0.5)
    ws.transport.abort()
    await eventually(lambda: relay.active == 0)
    # Only the stub game's own end of the socket should remain open.
    await eventually(lambda: _open_fds() == before + 1)
    conn.resume()
    # The client's bytes never reached the game, and the log says so.
    assert any(line.endswith(" reason=game-held-open") for line in lines), lines
