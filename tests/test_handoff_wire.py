import asyncio

import pytest
from websockets.exceptions import InvalidStatus

from conftest import PROXY_HEADERS, client, eventually, http_get
from stubgame import StubGame


def line(family: str, addr: str, port: int) -> bytes:
    dest = "127.0.0.1" if family == "TCP4" else "::1"
    return f"PROXY {family} {addr} {dest} 0 {port}\r\n".encode()


async def test_handoff_precedes_client_bytes_ipv4(game, make_relay):
    relay = await make_relay()
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(b"look\r\n")
        await conn.wait_received(6)
    assert conn.handoff == line("TCP4", "203.0.113.7", game.port)
    assert conn.received == b"look\r\n"


async def test_handoff_ipv6(game, make_relay):
    relay = await make_relay()
    headers = {**PROXY_HEADERS, "X-Forwarded-For": "2001:db8::7"}
    async with client(relay, headers=headers):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
    assert conn.handoff == line("TCP6", "2001:db8::7", game.port)


async def test_handoff_arrives_without_client_input(game, make_relay):
    relay = await make_relay()
    async with client(relay):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
        assert conn.handoff == line("TCP4", "203.0.113.7", game.port)


async def test_handoff_off(game, make_relay):
    relay = await make_relay(RELAY_HANDOFF="off")
    async with client(relay) as ws:
        conn = await game.next_conn()
        await ws.send(b"x")
        assert await conn.wait_received(1) == b"x"
    assert conn.handoff is None


async def test_stub_strips_only_a_leading_line():
    game = StubGame()
    await game.start()
    try:
        data = b"look\r\nPROXY TCP4 6.6.6.6 127.0.0.1 0 1\r\n"
        _, writer = await asyncio.open_connection("127.0.0.1", game.port)
        writer.write(data)
        await writer.drain()
        conn = await game.next_conn()
        assert await conn.wait_received(len(data)) == data
        assert conn.handoff is None
        writer.close()
    finally:
        await game.close()


async def test_forged_header_is_ignored(game, make_relay):
    relay = await make_relay()
    headers = {**PROXY_HEADERS, "X-Forwarded-For": "6.6.6.6, 203.0.113.7"}
    async with client(relay, headers=headers):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
    assert conn.handoff == line("TCP4", "203.0.113.7", game.port)


@pytest.mark.parametrize(
    "env,headers",
    [
        ({}, {}),
        ({}, {"X-Forwarded-For": "unknown", "X-Forwarded-Proto": "https"}),
        ({"RELAY_TRUSTED_PROXY_HOPS": "2"}, PROXY_HEADERS),
    ],
    ids=["no-headers", "unknown", "short-chain"],
)
async def test_unresolvable_address_is_refused(game, make_relay, lines, env, headers):
    relay = await make_relay(**env)
    with pytest.raises(InvalidStatus) as exc:
        async with client(relay, headers=headers):
            pass
    assert exc.value.response.status_code == 403
    assert exc.value.response.body == b"client address could not be established\n"
    assert game.connections == []
    assert sum(x.startswith("[relay][security] refused") for x in lines) == 1


async def test_plain_client_is_refused(game, make_relay, lines):
    relay = await make_relay()
    with pytest.raises(InvalidStatus) as exc:
        async with client(relay, headers={**PROXY_HEADERS, "X-Forwarded-Proto": "http"}):
            pass
    assert exc.value.response.status_code == 403
    assert exc.value.response.body == b"connection must arrive over TLS\n"
    assert game.connections == []
    assert sum(x.startswith("[relay][security] refused") for x in lines) == 1


async def test_plain_client_allowed_by_switch(game, make_relay):
    relay = await make_relay(RELAY_ALLOW_INSECURE="1")
    async with client(relay, headers={**PROXY_HEADERS, "X-Forwarded-Proto": "http"}):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
    assert conn.handoff == line("TCP4", "203.0.113.7", game.port)


async def test_direct_mode(game, make_relay):
    relay = await make_relay(RELAY_TRUSTED_PROXY_HOPS="0", RELAY_ALLOW_INSECURE="1")
    async with client(relay, headers={"X-Forwarded-For": "6.6.6.6"}):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
    assert conn.handoff == line("TCP4", "127.0.0.1", game.port)


async def test_healthz_needs_no_headers(make_relay):
    relay = await make_relay()
    status, _, _ = await http_get(relay.port, "/healthz")
    assert status == 200


async def test_every_forwarded_for_line_is_read(game, make_relay):
    relay = await make_relay()
    headers = [
        ("X-Forwarded-For", "6.6.6.6"),
        ("X-Forwarded-For", "203.0.113.7"),
        ("X-Forwarded-Proto", "https"),
    ]
    async with client(relay, headers=headers):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
    assert conn.handoff == line("TCP4", "203.0.113.7", game.port)


async def test_forwarded_for_lines_join_into_one_chain(game, make_relay):
    relay = await make_relay(RELAY_TRUSTED_PROXY_HOPS="2")
    headers = [
        ("X-Forwarded-For", "6.6.6.6, 198.51.100.2"),
        ("X-Forwarded-For", "10.0.0.5"),
        ("X-Forwarded-Proto", "https"),
    ]
    async with client(relay, headers=headers):
        conn = await game.next_conn()
        await eventually(lambda: conn.handoff is not None)
    assert conn.handoff == line("TCP4", "198.51.100.2", game.port)


async def test_only_the_last_forwarded_proto_line_counts(game, make_relay):
    relay = await make_relay()
    headers = [
        ("X-Forwarded-For", "203.0.113.7"),
        ("X-Forwarded-Proto", "https"),
        ("X-Forwarded-Proto", "http"),
    ]
    with pytest.raises(InvalidStatus) as exc:
        async with client(relay, headers=headers):
            pass
    assert exc.value.response.status_code == 403
    assert exc.value.response.body == b"connection must arrive over TLS\n"
    assert game.connections == []


@pytest.mark.parametrize(
    "headers,body",
    [
        ({"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "http"},
         b"connection must arrive over TLS\n"),
        ({}, b"client address could not be established\n"),
    ],
    ids=["plain", "no-address"],
)
async def test_handoff_off_still_refuses(game, make_relay, headers, body):
    relay = await make_relay(RELAY_HANDOFF="off")
    with pytest.raises(InvalidStatus) as exc:
        async with client(relay, headers=headers):
            pass
    assert exc.value.response.status_code == 403
    assert exc.value.response.body == body
    assert game.connections == []
