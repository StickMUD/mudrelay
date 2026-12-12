# mudrelay first release: design

Status: approved 2026-12-06. Requirements: [issue #1](https://github.com/StickMUD/mudrelay/issues/1).
Requirement numbers below (R1 to R32) refer to that issue.

## Intent

A web page cannot open a TCP socket, so a browser client reaches a telnet MUD
only through a relay. When somebody else runs that relay, they see everything
the player types and the game sees the relay's address instead of the
player's. `mudrelay` is the relay a game runs for itself: it accepts WebSocket
connections behind the game's own TLS proxy and copies the telnet byte stream
to and from the game over loopback.

```
browser / app --wss--> nginx or apache (TLS) --ws--> mudrelay (loopback) --TCP--> game (loopback port)
```

It is a sibling of [`mudauth`](https://github.com/StickMUD/mudauth) and keeps
its shape: one small process, one env file, loopback only, usable by any game.

Two other codebases will be written against the documents this release ships:
game servers (the hand-off) and web clients (the WebSocket contract). The
wire contract therefore has to be exact, and it has to be stable.

## Goals

- Every requirement in issue #1, R1 to R32.
- A hand-off a mudlib author can implement from the docs alone, with test
  vectors.
- Bounded memory per connection and in total.

## Non-goals

- A web client, any message format other than the telnet stream, relaying to
  a destination the client chooses, terminating TLS, parsing telnet.
- MNES `IPADDRESS` injection (open question 3). It would need the relay to
  parse and join telnet negotiation, which R4 rules out.
- The RFC 7239 `Forwarded` header, PROXY protocol v2, a Homebrew formula.

## Anti-goals

- An open proxy. Nothing in a request may influence where bytes go.
- Failing open. A connection whose address or encryption state cannot be
  established is refused. The relay never falls back to the loopback peer
  address. (Direct mode, below, uses the peer address because the operator
  configured it to, and it is a development mode.)
- Secrets in logs. No payload byte, request path or query string is ever
  logged, by the relay or by a library it uses.

## Decisions on the open questions

1. **Hand-off format: PROXY protocol v1, with encryption state by policy.**
2. **Dependencies: Python 3.11+ and the `websockets` package.**
3. **MNES `IPADDRESS`: not planned.**

## Approaches considered

### Hand-off format

| Option | Trade-off |
|---|---|
| PROXY v1, fixed filler fields (chosen) | One text line, parsed with a split in any mudlib. Has no field for TLS state, and three of its fields are unknown to the relay. |
| PROXY v1, real ports from extra proxy headers | Gives the client's source port, which helps abuse reports behind carrier NAT. Costs two more headers to trust and configure. Can be added later without changing the format, because the fields already exist. |
| PROXY v2 | Carries TLS state in a TLV. Binary, and harder to consume from an interpreted mudlib. |
| A format of our own | Both facts on one line, but nothing else speaks it. |

Chosen: v1 with fixed filler. TLS state is covered by policy instead of by a
field: by default the relay refuses any client that did not arrive encrypted,
so a game can treat everything on its relay port as encrypted.

### How the relay is built

| Option | Trade-off |
|---|---|
| `websockets` asyncio server plus asyncio streams to the game (chosen) | One event loop, two small copy loops per connection. The library already provides the handshake hooks, ping and timeout, a message size cap, and flow control in both directions. |
| `websockets` Sans-I/O protocol on our own transport | Full control of buffering, but re-implements what the asyncio server already does correctly. |
| Threaded server, as `mudauth` uses | Two threads per player for connections that are idle most of the time, and a harder clean shutdown. |

## Architecture

One process, one asyncio event loop, no threads, no state on disk.

```
src/mudrelay/
  __init__.py   version
  cli.py        serve, check, env-file loading (same conventions as mudauth)
  config.py     environment -> validated, frozen settings; ValueError on anything unusable
  address.py    client address and encryption state from the handshake (pure functions)
  handoff.py    the PROXY v1 line (pure function)
  server.py     listener, handshake checks, limits, copy loops, logging, shutdown
```

`address.py` and `handoff.py` take plain values and return plain values, so
the security-relevant rules are unit-tested without a socket.

### Life of a connection

1. **HTTP request arrives.** A request for `/healthz` that is not a WebSocket
   upgrade gets `200 {"ok": true}`. Any other request without an upgrade gets
   the library's `426`. An upgrade request is relayed whatever its path,
   `/healthz` included.
2. **Handshake checks**, in this order, each refusing with HTTP `403` and a
   one-line body before the upgrade, and each logged with a
   `[relay][security]` prefix:
   1. the client address cannot be resolved (see below);
   2. the client did not arrive encrypted and `RELAY_ALLOW_INSECURE` is off;
   3. the `Origin` header is on the deny list.
3. **Subprotocol** is selected (see below) and the handshake completes. The
   request path and query string are ignored: every path reaches the same
   game (R7).
4. **Caps.** If the total or per-address cap is already reached, the relay
   closes with `1013` and a short reason, and does not contact the game.
5. **Game connection.** The relay connects to `RELAY_GAME` at once, without
   waiting for client input (R13), with a 5 second timeout. On failure it
   closes with `1011 game unreachable` and logs it (R15).
6. **Hand-off.** Unless turned off, the PROXY v1 line is the first thing
   written to the game socket.
7. **Copy loops** run until either side ends:
   - game to client: read up to 64 KiB, send as one binary frame, wait for
     the send to drain;
   - client to game: receive one message as raw bytes without decoding (a
     text frame is thereby its UTF-8 bytes, R2), write, wait for the drain.
8. **End.** Game closes: bytes already read are sent, then close `1000`.
   Client closes or errors: the game socket is closed. Either way the other
   loop is cancelled and a disconnect line is logged.

Refusals in step 2 use an HTTP status because nothing about those requests
should cost a completed handshake. Step 4 uses a close code because a browser
cannot read the status of a failed handshake, and "the game is full" or "too
many connections from your address" is something a client should be able to
show a player.

### Client address (R8)

`RELAY_TRUSTED_PROXY_HOPS` is the number of proxies that append to
`X-Forwarded-For` between the client and the relay. Default 1.

- **1 or more.** The socket peer must be loopback, otherwise the request is
  refused: with a proxy configured, a direct caller is not that proxy, and its
  headers are hearsay. All `X-Forwarded-For` lines are read as one
  comma-separated list. The element `hops` from the right is the client. It
  must be a bare IPv4 or IPv6 literal: no port, no brackets, no zone id. A
  missing header, a list shorter than `hops`, or an element that is not an
  address is a refusal. There is no fallback to `X-Real-IP` and none to the
  peer address.
- **0 (direct mode).** No proxy is trusted. Forwarding headers are ignored,
  the socket peer is the client, and the connection counts as not encrypted.
  This is the local development mode: a browser cannot set forwarding
  headers, so without it the plain-`ws://` switch in open question 1 would
  need a local proxy to be usable at all. On the default loopback bind the
  game is handed `127.0.0.1` as the client, which is true. The relay refuses
  to start with hops 0 unless `RELAY_ALLOW_INSECURE=1`, because otherwise it
  could accept nobody, and it warns at startup.

The counting rule is `mudauth`'s. The relay departs from `mudauth` in four
ways, all stricter except the last:

- no `X-Real-IP` fallback when `X-Forwarded-For` is absent;
- no fallback to the loopback peer (`mudauth` needs that for the game's own
  calls; the relay has no such caller);
- a non-loopback peer is refused when a proxy is configured, where `mudauth`
  uses the peer's address;
- hops may be 0, which `mudauth` rejects. R8 says "the same rule `mudauth`
  uses"; this is a deliberate addition for development.

**The proxy must be on the same host** in this release. With a proxy
configured, only a loopback peer is believed. `RELAY_ALLOW_NONLOOPBACK_BIND`
therefore serves direct mode only, for example testing from another device on
a LAN. A proxy in another container or on another host would need a list of
trusted proxy addresses, which is not built.

### Encryption state (R9)

With hops of 1 or more, the last value of the last `X-Forwarded-Proto` line is
the one the adjacent proxy wrote. `https` or `wss`, case-insensitive, means
encrypted. Anything else, or no header, means not encrypted, and the request
is refused unless `RELAY_ALLOW_INSECURE=1`. The connect log line records
`tls=yes` or `tls=no`.

The relay can only know what the adjacent proxy tells it. With a single proxy
that terminates TLS, as in the shipped configs, the header is the client's
own scheme. With more than one hop (a CDN in front of nginx, say) the adjacent
proxy sees only the leg from the edge, so `docs/deploy.md` requires the
operator to make the edge refuse plain HTTP and to have the inner proxy pass
the edge's scheme through. It also requires the inner proxy to accept
connections only from the proxy in front of it. A client that can reach the
inner proxy directly can put any address it likes at the position the relay
reads, and any scheme it likes in `X-Forwarded-Proto`. The relay does not try
to verify either requirement, just as it cannot verify the hop count.

### Hand-off (R10, R11)

Exactly one line, ASCII, ending in CR LF, written before any client bytes:

```
PROXY TCP4 <client> 127.0.0.1 0 <game-port>\r\n
PROXY TCP6 <client> ::1 0 <game-port>\r\n
```

- `<client>` is the resolved address in canonical form: dotted quad for IPv4;
  RFC 5952 (lowercase, compressed) for IPv6.
- An IPv4-mapped IPv6 address (`::ffff:203.0.113.7`) is written as `TCP4`
  with the IPv4 address, so a site ban matches whichever way the proxy
  reported it.
- The destination address is the loopback address of the client's family.
  The source port is `0`. The destination port is the port in `RELAY_GAME`.
  These three are filler: PROXY v1 requires them and requires both addresses
  to be the same family, but only the family and the client address carry
  information. The docs tell game authors to parse and ignore them.
- The relay never sends `PROXY UNKNOWN`.

`RELAY_HANDOFF=off` writes nothing. The encryption policy still applies.

Test vectors live in `docs/handoff-vectors.json`: forwarded address in, exact
line out, plus inputs that must be refused. The test suite reads that file, so
the documented vectors cannot drift from the code, and a game author can run
their own parser against the same file.

| Forwarded address | Line (game port 4000) |
|---|---|
| `203.0.113.7` | `PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n` |
| `2001:db8::7` | `PROXY TCP6 2001:db8::7 ::1 0 4000\r\n` |
| `2001:0DB8:0:0:0:0:0:7` | `PROXY TCP6 2001:db8::7 ::1 0 4000\r\n` |
| `::ffff:203.0.113.7` | `PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n` |
| `203.0.113.7:51234`, `[2001:db8::7]`, `fe80::1%eth0`, `unknown`, empty | refused at the handshake |

### The game's half of the contract (R12)

`docs/integrating.md` states it in these terms:

1. Reserve one port for the relay. Firewall it. Treat a connection as relayed
   only if it arrived on that port and its peer is loopback: both, not either.
2. On a relayed connection, read up to the first CR LF. If there is none
   within 107 bytes, or the line does not parse, close and log. Never continue
   as a loopback player.
3. Split the line on single spaces. There are exactly six fields. Field 1 is
   `PROXY`. Field 2 is `TCP4` or `TCP6`. Field 3 is the client address and
   must parse as that family. Ignore fields 4 to 6.
4. Everything after the CR LF is the telnet stream, and may arrive in the same
   read as the line.
5. The game may send without waiting for the line. Telnet negotiation should
   start on connect as usual.
6. A relayed connection that closes without sending anything is
   `mudrelay check`, and one that closes right after the line is a client
   that left at once. Neither is an error.
7. The same bytes on any public port are ordinary player input.
8. With `RELAY_ALLOW_INSECURE` off (the default), every relayed connection
   arrived encrypted. A game that relies on this must never run its relay
   with that switch on.
9. A game that ends a relayed connection itself should first read what has
   arrived: the line, and any client bytes after it. Closing a socket with
   unread input sends a reset, which throws away any output the game's
   kernel has not yet sent on.
10. With `RELAY_HANDOFF=off` there is no line. The first bytes on the relay
    port are the telnet stream, every player's address is the loopback peer,
    and the game must skip points 2 to 4. The relay and the game have to
    agree on this setting: a game that expects the line will reject the first
    command it receives, and a game that does not expect it will treat the
    line as player input.

### Subprotocols (R5, R6)

Known names, in the relay's order of preference: `telnet.mudstandards.org`,
`telnet`, `binary`. The relay selects the first name in that list that the
client offered, whatever order the client used. A client that offers none is
accepted with none selected. A client that offers only unknown names is
accepted with none selected. All cases get the same framing.

The library's default selection rejects the last two cases, so the relay
supplies its own selector.

Accepting a client that offered only unknown names helps non-browser clients
only. A browser that offered a list fails the connection itself when the
response selects none, so `docs/protocol.md` tells browser clients to offer
at least one known name or offer no list at all.

### Lifetime, pings and backpressure (R13 to R18)

- **Pings.** The library sends a ping every `RELAY_PING_INTERVAL` seconds and
  closes a client that has not answered within `RELAY_PING_TIMEOUT`. The game
  socket is then closed and the disconnect is logged as `ping-timeout`.
  An interval of 0 turns pings off.
- **A client that stops reading.** The library's ping waits behind output the
  client is not reading, so it cannot catch a client that vanished while the
  game keeps talking. The relay gives each write to the client
  `RELAY_PING_INTERVAL` plus `RELAY_PING_TIMEOUT` (the timeout alone when pings
  are off), then drops the TCP connection without a close frame, which would
  only queue behind the unread output.
- **Client leaves first.** Bytes the client sent before leaving are still
  delivered, even while the game is sending output: after the last byte the
  relay sends end-of-file, stops copying game output, and reads and discards
  it until the game closes its side. It does not close first, because closing
  a socket with unread input sends a reset, and a reset throws away the
  client's bytes still queued in the relay's kernel. The game gets
  `RELAY_PING_TIMEOUT` for all of this, then its socket is closed. Whatever a
  game that is not reading has left untaken when that time runs out is
  dropped.
- **Backpressure.** Each copy loop reads one chunk, then waits until it has
  been written before reading the next. A slow client blocks the send, so the
  relay stops reading the game and the kernel buffer pushes back on it. A slow
  game blocks the socket drain, so the relay stops receiving; the library's
  inbound queue (16 frames) fills and it stops reading the client's socket.
  Worst case per connection is about 16 times the message cap inbound plus
  small fixed write buffers.
- **Known interaction.** While the relay is not reading a client's socket
  because the game has stalled, that client's pongs go unread too. A client
  that keeps sending into a game that stays stalled for longer than the ping
  interval plus the ping timeout is dropped with `1011`. This is accepted and
  documented: it needs sustained input into a game that has stopped reading.
- **Shutdown.** `SIGTERM` and `SIGINT` close the listener, close every
  WebSocket with `1001`, close the game sockets, wait for the handlers, and
  exit 0. Connections still open after `RELAY_PING_TIMEOUT` are dropped, so a
  client that is not reading cannot hold shutdown up. A game that is not
  reading gets another `RELAY_PING_TIMEOUT` to take what clients sent, and a
  connection still dialling the game finishes or gives up within 5 s, so a
  service manager's stop timeout should allow twice `RELAY_PING_TIMEOUT` plus
  5 s.
- **No half-close.** When either side ends, both end.

### Limits (R19 to R21)

- One client message larger than `RELAY_MAX_MESSAGE_BYTES` closes the
  connection with `1009`.
- `RELAY_MAX_CONNECTIONS` caps simultaneous connections in total.
- `RELAY_MAX_CONNECTIONS_PER_ADDRESS` caps them per client. An IPv4 client is
  counted by address. An IPv6 client is counted by its /64, since one
  subscriber normally holds a whole /64 and could otherwise sidestep the cap.
  An IPv4-mapped IPv6 address (`::ffff:a.b.c.d`) is first converted to IPv4,
  as it is for the hand-off, and counted as an IPv4 client.
  The hand-off still carries the full address.
- `RELAY_DENY_ORIGINS` is a comma-separated list of exact origins, compared
  case-insensitively. Empty by default: any origin, and no origin, is
  allowed.
- `permessage-deflate` is off unless `RELAY_COMPRESSION=1`.

### Logging (R22, R23)

Plain lines on stdout, flushed, prefixed `[relay]`, in `key=value` form.

```
[relay] connect id=12 client=203.0.113.7 tls=yes origin='https://client.example' subprotocol=telnet.mudstandards.org
[relay] disconnect id=12 client=203.0.113.7 duration=1843.2s bytes_in=5120 bytes_out=912345 reason=client-closed
[relay][security] refused: X-Forwarded-For has 1 element(s), RELAY_TRUSTED_PROXY_HOPS=2
```

- `bytes_in` is client to game, `bytes_out` is game to client. The hand-off
  line is not counted.
- `reason` is one of `client-closed`, `game-closed`, `game-unreachable`,
  `ping-timeout`, `message-too-big`, `cap-total`, `cap-address`, `shutdown`,
  `error`, `game-held-open`. A reset from the game socket counts as
  `game-closed`. `game-held-open` takes the place of `client-closed` when the
  client left first and the game then failed to close within
  `RELAY_PING_TIMEOUT`: the client's last bytes may not have reached the
  game. A client
  dropped because it stopped reading counts as `ping-timeout`: one send to it
  waited as long as keepalive lets a silent client live (ping interval plus
  ping timeout). `error` is followed by the exception
  class in parentheses, or by `close N` when the library closed the
  connection with code N for a protocol fault. A client's own close code is
  never taken as the reason: whatever code it sends, the reason is the one a
  normal close would get.
- `Origin` and anything else taken from the request is logged through `repr`
  and truncated, so a header cannot forge a log line.
- The `websockets` library logs through the standard `logging` module, and at
  debug level it prints frames. The relay detaches that logger completely and
  writes its own lines, so no setting can turn payload logging on. An
  unexpected exception in a handler is logged by class name only. The
  library's own errors are reported as `[relay] library error: <fixed
  message> (<class> at <file>:<line>)`, without the exception's text.

### Configuration (R24, R27)

Environment variables, with `--env-file` loading a `KEY=VALUE` file exactly as
`mudauth` does (values already in the environment win).

| Variable | Default | Meaning |
|---|---|---|
| `RELAY_BIND` | `127.0.0.1:7710` | Listener. |
| `RELAY_GAME` | none, required | `host:port` of the game's relay port. |
| `RELAY_TRUSTED_PROXY_HOPS` | `1` | Appending proxies in front. `0` is direct mode. |
| `RELAY_HANDOFF` | `proxy-v1` | `proxy-v1` or `off`. |
| `RELAY_ALLOW_INSECURE` | `0` | Accept clients that did not arrive over TLS. Development only. |
| `RELAY_ALLOW_NONLOOPBACK_BIND` | `0` | Permit a `RELAY_BIND` that is not loopback. |
| `RELAY_PING_INTERVAL` | `30` | Seconds. `0` turns pings off. |
| `RELAY_PING_TIMEOUT` | `20` | Seconds to wait for a pong. |
| `RELAY_MAX_MESSAGE_BYTES` | `65536` | Largest single client message. |
| `RELAY_MAX_CONNECTIONS` | `500` | Simultaneous connections in total. |
| `RELAY_MAX_CONNECTIONS_PER_ADDRESS` | `8` | Simultaneous connections per client. |
| `RELAY_DENY_ORIGINS` | empty | Comma-separated origins to refuse. |
| `RELAY_COMPRESSION` | `0` | `1` offers `permessage-deflate`. |

The relay refuses to start, with `[relay] configuration error: ...` on stderr
and exit code 2, when:

- `RELAY_GAME` is missing or unparseable, or any number is not a number or is
  out of range;
- `RELAY_BIND` is not loopback and `RELAY_ALLOW_NONLOOPBACK_BIND` is not `1`;
- `RELAY_TRUSTED_PROXY_HOPS` is `0` and `RELAY_ALLOW_INSECURE` is not `1`;
- `RELAY_HANDOFF` is not a known mode;
- a `RELAY_DENY_ORIGINS` entry is neither `null` nor an origin as a browser
  sends it (`scheme://host[:port]`, punycode host, no default port).

Not refused, but warned about at startup and by `check`: a `RELAY_GAME` host
that is not loopback (the stream and the hand-off would cross a network in the
clear, and the game could no longer check for a loopback peer),
`RELAY_ALLOW_INSECURE=1`, and `RELAY_HANDOFF=off`.

### Commands (R25, R26)

- `mudrelay serve [--env-file FILE] [--bind HOST:PORT]`. When it cannot listen
  on `RELAY_BIND` (the port is taken, the address is not on this host, the
  name does not resolve, or the port needs privileges), it prints `[relay] cannot listen on <host:port>:
  <reason>` on stderr and exits 1.
- `mudrelay check [--env-file FILE]` prints the effective settings and any
  warnings, then opens a TCP connection to `RELAY_GAME` and closes it without
  sending anything. Exit 0 when clean, 1 when there are warnings or the game
  does not answer, 2 on a configuration `serve` would refuse to start on.
  (`mudauth check` reports some of those as 1; here `serve` and `check` share
  one validation and one code.)
- `mudrelay --version`

## Documents shipped

| File | Reader | Content |
|---|---|---|
| `README.md` | operators | What it is, install, run, configuration table. |
| `docs/protocol.md` | web client and game authors | The WebSocket contract (subprotocols, framing, refusals, close codes) and the hand-off format with worked examples. |
| `docs/handoff-vectors.json` | game authors, the test suite | Test vectors. |
| `docs/integrating.md` | game authors | The game's half of the contract, and advertising the endpoint through the MSSP `WEBSOCKET` variable. |
| `docs/deploy.md` | operators | systemd, nginx and Apache, as R28 lists. One gap: Apache has no built-in limit on the rate of new connections, so its block points to `mod_qos` or `mod_evasive`, as `mudauth`'s does, and the relay's own caps are the backstop. |
| `deploy/` | operators | `mudrelay.service`, `nginx/mudrelay.conf`, `apache/mudrelay.conf`. |
| `.env.example`, `SECURITY.md`, `CHANGELOG.md` | operators | As in `mudauth`. |
| `AGENTS.md` with `CLAUDE.md` as a symlink to it | contributors and coding agents | Repo rules. |

Close codes a web client can rely on:

| Code | Meaning |
|---|---|
| `1000` | The game closed the connection. |
| `1001` | The relay is shutting down. |
| `1009` | A client message exceeded the size cap. |
| `1011` | The game is unreachable, the client stopped answering pings, or an internal error. |
| `1013` | A connection cap is reached. Try again later. |

## Tests (R31, R32)

`pytest`, with `pytest-asyncio` for the async cases. Integration tests start a
stub TCP game and the relay on ephemeral loopback ports and drive them with
the `websockets` client. The test client is a loopback peer, so it plays the
proxy and sets the forwarding headers itself.

Coverage is the list in R31, plus:

- every refusal path leaves no connection at the stub game;
- a path, query string and unusual headers never change where the relay
  connects;
- a marker placed in the query string and in the payload appears nowhere in
  captured output, on accepted, refused and malformed requests;
- the documented vectors in `docs/handoff-vectors.json` match the code.

CI runs `ruff check`, `pytest`, and a build with `twine check` on Python 3.11
to 3.14 for every push and pull request, and a DCO job that fails a pull
request containing a commit without a `Signed-off-by` trailer.

## Delivery

Each step is its own pull request from a fork, tests first, squash-merged.
Each builds on the one before, so the next starts only after the previous is
merged. The builder opens the pull request and stops; the maintainer says
when to merge.

1. Scaffolding: package skeleton, CLI stub, ruff, pytest, CI with the DCO
   check, `AGENTS.md` and the `CLAUDE.md` symlink.
2. Byte-transparent relay to a fixed destination.
3. Subprotocol selection.
4. Client address and hand-off.
5. Lifetime, pings and backpressure.
6. Limits and logging.
7. Deploy and integration docs.
8. Release 0.1.0 to PyPI through a tag-triggered workflow with trusted
   publishing, as `mudauth` does.

A PyPI version is permanent and games will code against the hand-off, so the
`v0.1.0` tag waits for an acceptance run that matches the issue's "Done
when": a browser client, through nginx or Apache, through `mudrelay`, to a
real game that parses the hand-off, negotiating telnet and GMCP and showing
the client's real address. Until then a game integrates against `main`
(`pip install git+https://github.com/StickMUD/mudrelay`). If that run finds
a flaw in the contract, it is fixed before anything is published.

Steps only the maintainer can do: confirm the `mudrelay` name on PyPI,
register the trusted publisher and the `pypi` environment, provide the game
for the acceptance run, and push the tag.

Conventions: Conventional Commit subjects (as this repo's history already
uses), every commit signed off, `websockets>=17,<18` as the only runtime
dependency, `dev` extra with `ruff`, `pytest`, `pytest-asyncio`, `build`,
`twine`. This directory (`docs/superpowers/`) is left out of the sdist.

## Left to the builder

- Internal names and the split of tests across files.
- How the backpressure tests prove a stall without being timing-sensitive.
- Exact wording of log and error messages, within the fields fixed above.
- The contents of `AGENTS.md` beyond: DCO sign-off, no private StickMUD paths
  or internals in this public repo, tests first, the commands to run.
