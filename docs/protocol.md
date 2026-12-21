# mudrelay protocol

`mudrelay` carries a telnet MUD's byte stream between a WebSocket client and
the game, unchanged in both directions. This document is the contract for the
two sides that talk to it:

- [Web clients](#web-clients): what a browser or app sees on the WebSocket.
- [Games](#games): the one line the relay writes to the game before the stream.

How to run it is in [deploy.md](deploy.md). What a game has to do with the
line is in [integrating.md](integrating.md).

```text
browser / app --wss--> nginx or Apache (TLS) --ws--> mudrelay (loopback) --TCP--> game (loopback port)
```

## Web clients

### URL

The URL is whatever the game's operator publishes, for example
`wss://mud.example/ws`. The game may also advertise it through the MSSP
`WEBSOCKET` variable (see [integrating.md](integrating.md#mssp)).

The path and the query string choose nothing: every path the proxy forwards
reaches the same game. Nothing in the request can change where the relay
connects.

Keep secrets out of the URL. The relay never logs it, but the proxy in front
of it may: send sign-in tokens over the stream, as the game expects them.

### HTTP version

Open the WebSocket over HTTP/1.1. A client that sets up TLS itself, rather
than leaving it to a browser, should offer only `http/1.1` in ALPN on a
`wss://` connection. If it also offers `h2`, a proxy with HTTP/2 enabled may
choose it, and the WebSocket then needs RFC 8441, which the proxy may not
support: nginx (as of 1.31) does not, and Apache does only with
`H2WebSockets on`. A client that does not then fall back to HTTP/1.1 fails
before its handshake reaches the relay. Browsers carry a WebSocket over HTTP/2
only when the server advertises support for it
(`SETTINGS_ENABLE_CONNECT_PROTOCOL`), and use HTTP/1.1 otherwise.

### Subprotocols

The relay knows three names. In its order of preference:

1. `telnet.mudstandards.org`
2. `telnet`
3. `binary`

It selects the first name in that list that the client offered, whatever
order the client offered them in. A client that offers none of them, or no
list at all, is accepted with no subprotocol selected. The framing below is
the same in every case.

**Browsers:** offer at least one known name, or offer no list at all. A
browser that offered a list fails the connection itself when the response
selects none, so a list of only unknown names never connects from a browser,
although the relay accepted it.

```js
const ws = new WebSocket("wss://mud.example/ws", ["telnet.mudstandards.org", "telnet"]);
ws.binaryType = "arraybuffer";
```

### Framing

- **Game to client:** binary frames only. Each frame holds whatever the relay
  read from the game in one read, up to 64 KiB. Frame boundaries mean nothing:
  a telnet command or a line of text can be split across two frames, and one
  frame can hold several lines.
- **Client to game:** binary or text messages. The relay writes each
  message's bytes to the game unchanged once the whole message has arrived, so
  a fragmented message reaches the game after its last fragment. A text
  message is therefore its UTF-8 bytes. Binary messages are the safe choice: telnet commands (`IAC`, byte 255) are
  not valid UTF-8 on their own.
- **The stream is raw telnet.** The relay does not parse it, answer
  negotiation, or add anything to it. The client negotiates with the game
  exactly as a telnet client would, `IAC` doubling included.
- The game usually speaks first, as soon as the WebSocket opens. The relay
  connects to the game without waiting for the client to send anything.

### Refusals at the handshake

These are answered with an HTTP status before the upgrade, so a browser sees
only a failed connection (close code `1006`) and cannot read the reason. The
body is one line of text.

| Status | Body | When |
|---|---|---|
| `403` | `client address could not be established` | The proxy in front of the relay did not say who the client is in a form the relay accepts. An operator problem. |
| `403` | `connection must arrive over TLS` | The client connected with `ws://`, not `wss://`, or the proxy did not report the scheme. |
| `403` | `origin not allowed` | The page's `Origin` is on the operator's deny list. |
| `426` | an explanation from the WebSocket library | A plain HTTP request that is not a WebSocket upgrade. |
| `400` | an explanation from the WebSocket library | A malformed upgrade request. |
| `503` | an explanation from the WebSocket library | The relay is shutting down. |

`GET /healthz` without an upgrade answers `200` with `{"ok": true}`. It is for
the operator's monitoring and says nothing about whether the game is up.

### Close codes

After the handshake, the relay ends a connection with one of these codes. A
client can rely on them, and can show the reason text to the player. A client
that breaks the WebSocket protocol itself (an unmasked frame, say) is closed
by the library with the standard code for that fault, such as `1002`.

| Code | Reason text | Meaning |
|---|---|---|
| `1000` | | The game closed the connection. Usually the player quit or was disconnected by the game. |
| `1001` | | The relay is shutting down, normally for a restart. Reconnecting after a few seconds is reasonable. |
| `1009` | the sizes involved, from the WebSocket library | A client message exceeded the size cap. |
| `1011` | `game unreachable` | The relay could not connect to the game. The game is down or restarting. |
| `1011` | `keepalive ping timeout` | The client stopped answering pings. |
| `1011` | none | An internal error. |
| `1013` | `relay is full` | The relay's total connection cap is reached. Try again later. |
| `1013` | `too many connections from your address` | The per-address cap is reached. Close another connection first. |

A connection that ends without a close frame (`1006` in a browser) was dropped
at the TCP level: by a proxy, by the network, or by the relay because the
client stopped reading what the game sent.

### Pings

The relay sends a WebSocket ping every 30 seconds by default and closes a
client that does not answer within 20 seconds, with `1011`. Browsers answer
pings by themselves. Other clients must answer them, as RFC 6455 requires;
most WebSocket libraries do so automatically. The operator can change both
times, or turn pings off.

A client that stops reading what the game sends is dropped without a close
frame once one send to it has waited for the ping interval plus the ping
timeout (50 seconds with the defaults).

### Message size

One client message larger than the operator's cap (64 KiB by default) closes
the connection with `1009`. Typed input is nowhere near this. A client that
uploads something large should split it across several messages: the stream
is a byte stream, so the game sees the same bytes either way.

Compression (`permessage-deflate`) is off unless the operator turns it on. The
cap applies to the message after decompression.

## Games

### The hand-off line

Before any byte from the client, the relay writes exactly one line to the
game: a [PROXY protocol v1](https://www.haproxy.org/download/2.9/doc/proxy-protocol.txt)
header. It is ASCII and ends in CR LF.

```text
PROXY TCP4 <client> 127.0.0.1 0 <game-port>\r\n
PROXY TCP6 <client> ::1 0 <game-port>\r\n
```

Everything after the CR LF is the client's telnet stream.

The operator can turn the line off (`RELAY_HANDOFF=off`). The relay and the
game must agree on that setting; see [integrating.md](integrating.md).

### Rules

- `<client>` is the client's address in canonical form: a dotted quad for
  IPv4; RFC 5952 form (lowercase, zeros compressed) for IPv6.
- An IPv4-mapped IPv6 address (`::ffff:203.0.113.7`) is written as `TCP4` with
  the IPv4 address, so a site ban matches whichever way the proxy reported it.
- The other three fields are filler that PROXY v1 requires: the destination
  address is the loopback address of the client's family, the source port is
  `0`, and the destination port is the game port the relay was configured
  with. Parse them and ignore them.
- The relay never sends `PROXY UNKNOWN`. A client whose address it cannot
  establish is refused at the handshake and never reaches the game.
- The line is at most 107 bytes including the CR LF, the PROXY v1 maximum.
- The line is written before any client byte, but the client's first bytes
  may arrive in the same read as the line.
- When the client leaves, the game reads end-of-file after the client's last
  byte, and should then close the connection as it does for any player who
  hangs up. The relay waits up to `RELAY_PING_TIMEOUT` for that close. A
  game that has stopped reading and has not taken all of the client's bytes
  by then gets a reset instead. Bytes already in its receive buffer can
  still be read; any still on their way are lost.
- Unless the operator has turned on `RELAY_ALLOW_INSECURE`, every client
  arrived over TLS. PROXY v1 has no field for that; it is a policy of the
  relay, not part of the line.

### Examples

For a game port of 4000. CR LF is written as `\r\n`.

| Forwarded address | Line |
|---|---|
| `203.0.113.7` | `PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n` |
| `127.0.0.1` | `PROXY TCP4 127.0.0.1 127.0.0.1 0 4000\r\n` |
| `2001:db8::7` | `PROXY TCP6 2001:db8::7 ::1 0 4000\r\n` |
| `2001:0DB8:0:0:0:0:0:7` | `PROXY TCP6 2001:db8::7 ::1 0 4000\r\n` |
| `::1` | `PROXY TCP6 ::1 ::1 0 4000\r\n` |
| `ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff` | `PROXY TCP6 ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff ::1 0 4000\r\n` |
| `::ffff:203.0.113.7` | `PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n` |
| `::ffff:cb00:7107` | `PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n` |

These forwarded values are refused at the handshake, so no line is ever
written for them: an empty value, `unknown`, a host name, an address with a
port (`203.0.113.7:51234`), a bracketed address (`[2001:db8::7]`), an address
with a zone (`fe80::1%eth0`), an IPv4 address with a leading zero
(`010.0.0.1`), a short IPv4 address (`203.0.113`), and a network
(`203.0.113.7/32`).

### Test vectors

The same examples, machine-readable, are in
[handoff-vectors.json](handoff-vectors.json): `accepted` pairs a forwarded
address with the exact line, and `refused` lists the inputs that never reach
the game. The relay's own test suite reads that file, so the file cannot drift
from the code. Run your game's parser against every `line` in it.
