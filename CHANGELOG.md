# Changelog

## 0.1.1 — 2026-12-12

- Fix: `mudrelay serve` installs its SIGTERM and SIGINT handlers before it
  logs `[relay] listening on`, so a supervisor that stops the relay as soon
  as it reads that line gets a clean shutdown, with 1001 to every client,
  instead of exit status -15. A signal that arrives while the relay is
  starting closes it once it is up (#22).

## 0.1.0 — 2026-12-12

First public release.

- A loopback WebSocket relay that copies a telnet MUD's byte stream, unchanged, to and from one configured game port, with the `telnet.mudstandards.org`, `telnet` and `binary` subprotocols.
- A PROXY protocol v1 hand-off that tells the game the client's real address, read from the reverse proxy's `X-Forwarded-For`; clients that did not arrive over TLS are refused by default.
- Limits: a message size cap, total and per-address connection caps, an origin deny list, keepalive pings, and bounded memory per connection.
- `mudrelay serve` and `mudrelay check`.
- Docs for web clients, game authors and operators, hand-off test vectors, a systemd unit, and nginx and Apache configs.
