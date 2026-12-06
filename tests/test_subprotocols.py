import pytest

from conftest import client


@pytest.mark.parametrize(
    "offered,selected",
    [
        (["telnet.mudstandards.org"], "telnet.mudstandards.org"),
        (["telnet"], "telnet"),
        (["binary"], "binary"),
        (["binary", "telnet", "telnet.mudstandards.org"], "telnet.mudstandards.org"),
        (["binary", "telnet"], "telnet"),
        (["nope", "binary"], "binary"),
        (None, None),
        (["nope"], None),
        (["TELNET"], None),
    ],
)
async def test_selection(game, make_relay, offered, selected):
    relay = await make_relay()
    async with client(relay, subprotocols=offered) as ws:
        assert ws.subprotocol == selected
        conn = await game.next_conn()
        await conn.send(b"\xff\xfb\xc9")
        assert await ws.recv() == b"\xff\xfb\xc9"  # same framing in every case
        await ws.send(b"hi")
        assert await conn.wait_received(2) == b"hi"
