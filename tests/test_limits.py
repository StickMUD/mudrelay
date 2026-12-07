import asyncio

import pytest
from websockets.exceptions import ConnectionClosedError, InvalidStatus

from conftest import PROXY_HEADERS, client, eventually, raw_ws, unused_port

ALL = bytes(range(256))
FAST_PINGS = {"RELAY_PING_INTERVAL": "0.2", "RELAY_PING_TIMEOUT": "0.2"}


def from_(addr: str) -> dict[str, str]:
    return {**PROXY_HEADERS, "X-Forwarded-For": addr}


async def closed_with(ws) -> tuple[int, str]:
    with pytest.raises(ConnectionClosedError) as exc:
        async with asyncio.timeout(3):
            await ws.recv()
    return exc.value.rcvd.code, exc.value.rcvd.reason


async def relays(relay, game, headers=None) -> None:
    """A client from ``headers`` gets a game connection and its bytes arrive."""
    async with client(relay, headers=headers) as ws:
        conn = await game.next_conn()
        await ws.send(b"hello")
        assert await conn.wait_received(5) == b"hello"


async def test_message_cap(game, make_relay):
    relay = await make_relay(RELAY_MAX_MESSAGE_BYTES="1024")
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(b"x" * 1024)
        assert await conn.wait_received(1024) == b"x" * 1024
        await ws.send(b"x" * 1025)
        assert (await closed_with(ws))[0] == 1009
    await asyncio.wait_for(conn.closed.wait(), 2)


async def test_total_cap(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS="2")
    first = await client(relay, headers=from_("192.0.2.1"))
    second = await client(relay, headers=from_("192.0.2.2"))
    await game.next_conn()
    await game.next_conn()
    async with client(relay, headers=from_("192.0.2.3")) as third:
        assert await closed_with(third) == (1013, "relay is full")
    assert len(game.connections) == 2
    await first.close()
    await second.close()


async def test_slot_is_released_on_close(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS="1")
    async with client(relay):
        await game.next_conn()
    await eventually(lambda: relay.active == 0)
    await relays(relay, game)


async def test_slot_is_released_when_game_is_unreachable(make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS="1", RELAY_GAME=f"127.0.0.1:{unused_port()}")
    for _ in range(2):
        async with client(relay) as ws:
            assert (await closed_with(ws))[0] == 1011


async def test_slot_is_released_after_ping_timeout(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS="1", **FAST_PINGS)
    _, writer = await raw_ws(relay)
    await game.next_conn()
    await eventually(lambda: relay.active == 0, timeout=3)
    writer.close()
    await relays(relay, game)


async def test_per_address_cap(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS_PER_ADDRESS="1")
    async with client(relay, headers=from_("203.0.113.7")):
        await game.next_conn()
        async with client(relay, headers=from_("203.0.113.7")) as second:
            assert await closed_with(second) == (1013, "too many connections from your address")
        await relays(relay, game, from_("198.51.100.2"))


async def test_per_address_cap_counts_ipv6_by_64(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS_PER_ADDRESS="1")
    async with client(relay, headers=from_("2001:db8:1:2::1")):
        await game.next_conn()
        async with client(relay, headers=from_("2001:db8:1:2:ffff::9")) as second:
            assert (await closed_with(second))[0] == 1013
        await relays(relay, game, from_("2001:db8:1:3::1"))


async def test_mapped_and_plain_ipv4_share_a_slot(game, make_relay):
    relay = await make_relay(RELAY_MAX_CONNECTIONS_PER_ADDRESS="1")
    async with client(relay, headers=from_("::ffff:203.0.113.7")):
        await game.next_conn()
        async with client(relay, headers=from_("203.0.113.7")) as second:
            assert (await closed_with(second))[0] == 1013


async def test_origin_deny_list(game, make_relay, lines):
    relay = await make_relay(RELAY_DENY_ORIGINS="https://evil.example")
    with pytest.raises(InvalidStatus) as exc:
        async with client(relay, headers={**PROXY_HEADERS, "Origin": "https://EVIL.example"}):
            pass
    assert exc.value.response.status_code == 403
    assert exc.value.response.body == b"origin not allowed\n"
    assert game.connections == []
    await relays(relay, game, {**PROXY_HEADERS, "Origin": "https://good.example"})
    await relays(relay, game)


async def test_compression_off_by_default(game, make_relay):
    relay = await make_relay()
    async with client(relay, compression="deflate") as ws:
        await game.next_conn()
        assert ws.response.headers.get("Sec-WebSocket-Extensions") is None


async def test_compression_on(game, make_relay):
    relay = await make_relay(RELAY_COMPRESSION="1")
    async with client(relay, compression="deflate") as ws:
        conn = await game.next_conn()
        assert "permessage-deflate" in ws.response.headers["Sec-WebSocket-Extensions"]
        await ws.send(ALL)
        assert await conn.wait_received(len(ALL)) == ALL
        await conn.send(ALL)
        got = b""
        while len(got) < len(ALL):
            got += await ws.recv()
        assert got == ALL


async def test_message_cap_counts_decompressed_bytes(game, make_relay):
    relay = await make_relay(RELAY_MAX_MESSAGE_BYTES="1024", RELAY_COMPRESSION="1")
    async with client(relay, compression="deflate") as ws:
        conn = await game.next_conn()
        await ws.send(b"x" * 1024)
        assert await conn.wait_received(1024) == b"x" * 1024
        await ws.send(b"x" * 1025)  # a few bytes on the wire
        assert (await closed_with(ws))[0] == 1009


async def test_message_cap_counts_the_whole_fragmented_message(game, make_relay):
    relay = await make_relay(RELAY_MAX_MESSAGE_BYTES="1024")
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send([b"x" * 512, b"x" * 512])
        assert await conn.wait_received(1024) == b"x" * 1024
        await ws.send([b"x" * 600, b"x" * 600])
        assert (await closed_with(ws))[0] == 1009
