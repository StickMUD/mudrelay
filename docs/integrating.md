# Integrating a game with mudrelay

`mudrelay` connects to one port of your game over loopback and, before the
client's telnet stream, writes one line saying who the client is. Your game's
half of the contract is to read that line on that port, and only there. The
exact format, with examples, is in [protocol.md](protocol.md#games).

```text
PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n
```

## The contract

1. **Reserve one port for the relay. Firewall it. Treat a connection as
   relayed only if it arrived on that port and its peer is loopback: both, not
   either.** The line is a claim anyone can type; only the port and the
   loopback peer together show that the relay, and not a player, wrote it.
   Any process on the game's host can also reach a loopback port, so this
   holds only as far as you trust the host's other users and services.
2. **On a relayed connection, read up to the first CR LF. If there is none
   within 107 bytes, or the line does not parse, close and log. Never continue
   as a loopback player.** A connection that falls back to the peer address
   would give every such player the address `127.0.0.1`, which defeats site
   bans and may be trusted in ways a remote player is not.
3. **Split the line on single spaces. There are exactly six fields. Field 1 is
   `PROXY`. Field 2 is `TCP4` or `TCP6`. Field 3 is the client address and
   must parse as that family. Ignore fields 4 to 6.** The relay fills fields 4
   to 6 with fixed values that carry no information, and may fill them
   differently in a later version.
4. **Everything after the CR LF is the telnet stream, and may arrive in the
   same read as the line.** The client's first negotiation bytes can follow
   the line at once, and dropping them breaks negotiation.
5. **The game may send without waiting for the line. Telnet negotiation should
   start on connect as usual.** The relay connects only when a client is
   already there, and passes the game's bytes straight through.
6. **A relayed connection that closes without sending anything is
   `mudrelay check`, and one that closes right after the line is a client
   that left at once. Neither is an error.** Logging these as attacks would
   bury the ones that are.
7. **The same bytes on any public port are ordinary player input.** On a
   public port, a player who types `PROXY TCP4 ...` is just typing.
8. **With `RELAY_ALLOW_INSECURE` off (the default), every relayed connection
   arrived encrypted. A game that relies on this must never run its relay with
   that switch on.** PROXY v1 has no field for encryption, so the relay
   guarantees it by refusing everyone else instead.
9. **A game that ends a relayed connection itself (a ban, a full game, a
   message and then a disconnect) should first read what has arrived: the
   line, and any client bytes after it.** Closing a socket that still has
   unread input sends a reset instead of an orderly close, and the reset
   throws away any output the game's kernel has not yet sent on, so the
   player may never see the message.
10. **With `RELAY_HANDOFF=off` there is no line. The first bytes on the relay
    port are the telnet stream, every player's address is the loopback peer,
    and the game must skip points 2 to 4. The relay and the game have to agree
    on this setting.** A game that expects the line will reject the first
    command it receives, and a game that does not expect it will treat the
    line as player input.

## Parsing the line

In driver-neutral pseudocode, for a connection that has just arrived.
`HANDOFF` is false only when the relay runs with `RELAY_HANDOFF=off` (point 10):

```text
on connect(conn):
    if conn.local_port != RELAY_PORT:
        return                          # an ordinary player; no line expected
    if not is_loopback(conn.peer_address):
        close(conn); log("relay port reached from", conn.peer_address)
        return
    conn.awaiting_handoff = HANDOFF     # start telnet negotiation as usual

on bytes(conn, data):
    if not conn.awaiting_handoff:
        feed_telnet(conn, data); return
    conn.buffer += data
    end = find(conn.buffer, "\r\n")
    if end < 0:
        if length(conn.buffer) >= 107:
            close(conn); log("no PROXY line within 107 bytes")
        return                          # wait for more
    if end > 105:                       # the CR LF must end within 107 bytes
        close(conn); log("no PROXY line within 107 bytes"); return
    line = conn.buffer[0 : end]
    rest = conn.buffer[end + 2 :]
    fields = split(line, " ")           # single spaces; no trimming
    if length(fields) != 6 or fields[0] != "PROXY"
       or fields[1] not in ("TCP4", "TCP6")
       or not parses_as(fields[2], fields[1] == "TCP4" ? IPv4 : IPv6):
        close(conn); log("bad PROXY line"); return
    conn.client_address = fields[2]     # use this, never the peer address
    conn.awaiting_handoff = false
    if rest != "":
        feed_telnet(conn, rest)

on close(conn):
    if conn.awaiting_handoff:
        if conn.buffer == "":
            return                      # mudrelay check; not an error
        log("closed during the PROXY line")
```

Run your parser against every `line` in
[handoff-vectors.json](handoff-vectors.json). Each one must parse, and must
yield exactly its third field as the client's address.

Use a real address parser for field 3 where your language or driver has one.
Without one, a strict IPv4 check (four decimal parts, 0 to 255, no leading
zeros) is enough for a `TCP4` line, because the relay writes only canonical
forms. For a `TCP6` line, check the RFC 5952 shape: at most eight groups of one
to four lowercase hex digits separated by single colons, with at most one
`::` standing for the omitted zero groups.

## LPC drivers

Most LPC drivers process telnet themselves and hand the mudlib whole lines of
input. On such a driver:

- The first line of input on a relayed connection is the PROXY line, with the
  CR LF already removed. Check its length (at most 105 characters without the
  CR LF), parse it as above, and keep the address on the player object.
- Every place the mudlib asks the driver for a player's address (site bans,
  logging, the `who` list, rate limits, account records) must use the stored
  address on a relayed connection. The driver's own answer is the loopback
  address of the relay.
- To tell which port a connection arrived on, use the driver's query for it
  (LDMud: `query_mud_port(player)`), and compare the driver's view of the peer
  address with loopback.
- Let telnet negotiation start in the logon handler as it does for any other
  connection. The driver handles negotiation bytes that follow the line in the
  same read.

If your driver gives the mudlib raw bytes instead (character mode, or a
binary-safe connection object), follow the pseudocode above directly.

## Servers with native PROXY protocol support

Some servers and networking libraries can read a PROXY v1 header on a
listener themselves. If yours can, enable it on the relay port only, never on
a public port, and confirm that it:

- refuses a connection with a missing or malformed header instead of falling
  back to the peer address;
- accepts `TCP4` and `TCP6` (the relay never sends `UNKNOWN`);
- passes the bytes after the header to the telnet layer unchanged, including
  any that arrived in the same read.

Points 1 and 6 to 10 of the contract still apply.

## MSSP

A game that answers MSSP can advertise its WebSocket endpoint, so that clients
and crawlers find it without being told:

| Variable | Value |
|---|---|
| `WEBSOCKET` | A comma-separated list of URIs, for example `wss://mud.example/ws`. |
| `WEBSOCKET_SUBPROTOCOLS` | Optional. The subprotocol names a client should offer, for example `telnet.mudstandards.org,telnet,binary`. |

List only `wss://` URIs unless the relay runs with `RELAY_ALLOW_INSECURE=1`:
the relay refuses plain `ws://` clients by default.
