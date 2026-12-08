# mudrelay

`mudrelay` is a small WebSocket relay that a MUD runs for itself, so browser and
web-based clients can reach the game's telnet port.

A web page cannot open a TCP socket, so a browser client reaches a telnet MUD
only through a relay. When somebody else runs that relay, they see everything
the player types, and the game sees the relay's address instead of the
player's. `mudrelay` is the relay a game runs for itself: it accepts WebSocket
connections behind the game's own TLS proxy and copies the telnet byte stream,
unchanged, to and from one game port over loopback. Before the stream, it tells
the game who the client is in one PROXY protocol v1 line.

```text
browser / app --wss--> nginx or Apache (TLS) --ws--> mudrelay (loopback) --TCP--> game (loopback port)
```

- **Bytes, unchanged.** The relay never parses or joins telnet negotiation.
  GMCP, MCCP, MSDP and the rest pass through as the game and client speak them.
- **One destination.** The game port is fixed in configuration. Nothing in a
  request can change where the relay connects.
- **The player's real address.** The game reads it from the hand-off line on
  its relay port, so site bans and logs work for web players too.
- **Nothing secret in the logs.** No payload byte, request path or query string
  is ever logged.
- **One process, one env file.** Python 3.11+ and the `websockets` package,
  on Linux or another POSIX system; it does not run on Windows.

It is a sibling of [`mudauth`](https://github.com/StickMUD/mudauth) and keeps its
shape.

## Install

    pipx install mudrelay            # or: pip install mudrelay

Until the first release is on PyPI, install from the repository:

    pipx install git+https://github.com/StickMUD/mudrelay

## Run

    mudrelay serve --env-file .env   # listens on 127.0.0.1:7710
    mudrelay check --env-file .env   # validates config and reaches the game port

`.env` is yours to write: `RELAY_GAME` is the only setting you must give.
`pip` and `pipx` install only the Python code and the `mudrelay` command, so the
annotated template lives in the source; take it from a checkout or straight
from the repository:

    curl -fsSLO https://raw.githubusercontent.com/StickMUD/mudrelay/main/.env.example
    cp .env.example .env

Put a TLS reverse proxy in front and forward WebSocket upgrades on `/ws` to the
loopback listener. Reserve one game port for the relay and firewall it. See
[docs/deploy.md](docs/deploy.md) for systemd, nginx and Apache.

## Integrate your game

Your game reads one line on its relay port before the telnet stream:

    PROXY TCP4 203.0.113.7 127.0.0.1 0 4000\r\n

The contract, with pseudocode and notes for LPC drivers:
[docs/integrating.md](docs/integrating.md). The exact format, with test
vectors, and the WebSocket contract for web clients:
[docs/protocol.md](docs/protocol.md).

## Configuration

All settings are environment variables; `--env-file` loads a `KEY=VALUE` file
(values already in the environment win).

| Variable | Default | Meaning |
|----------|---------|---------|
| `RELAY_GAME` | none, required | `host:port` of the game's relay port. |
| `RELAY_BIND` | `127.0.0.1:7710` | Listener for the reverse proxy. Keep it on loopback. |
| `RELAY_ALLOW_NONLOOPBACK_BIND` | `0` | Permit a `RELAY_BIND` that is not loopback. Direct mode only. |
| `RELAY_TRUSTED_PROXY_HOPS` | `1` | Proxies that append to `X-Forwarded-For` in front of the relay. `0` is direct mode, for development. |
| `RELAY_HANDOFF` | `proxy-v1` | `proxy-v1` sends the PROXY line; `off` sends nothing. The game must agree. |
| `RELAY_ALLOW_INSECURE` | `0` | Accept clients that did not arrive over TLS. Development only. |
| `RELAY_PING_INTERVAL` | `30` | Seconds between pings. `0` turns pings off. |
| `RELAY_PING_TIMEOUT` | `20` | Seconds a client has to answer a ping. |
| `RELAY_MAX_MESSAGE_BYTES` | `65536` | Largest single client message. |
| `RELAY_MAX_CONNECTIONS` | `500` | Simultaneous connections in total. |
| `RELAY_MAX_CONNECTIONS_PER_ADDRESS` | `8` | Simultaneous connections per client address (per /64 for IPv6). |
| `RELAY_DENY_ORIGINS` | empty | Comma-separated origins to refuse, each `scheme://host[:port]` as a browser sends it (no default port), or `null`. |
| `RELAY_COMPRESSION` | `0` | `1` offers `permessage-deflate`. |

The relay refuses to start, with `[relay] configuration error: ...` and exit
code 2, on a missing or unusable value, a non-loopback `RELAY_BIND` without
`RELAY_ALLOW_NONLOOPBACK_BIND=1`, or direct mode without
`RELAY_ALLOW_INSECURE=1`. `mudrelay check` exits 2 on the same configurations,
1 when it has a warning or the game does not answer, and 0 when all is well.
When `serve` cannot listen on `RELAY_BIND`, because the port is taken, the
address is not on this host, the name does not resolve or the port needs
privileges, it prints `[relay] cannot listen on <host:port>: <reason>` and
exits 1.

## Security model

The relay trusts only a proxy on the same host: with a proxy configured, a
request from a peer that is not loopback is refused. It reads the client's
address from the `X-Forwarded-For` element your own proxy appended, never from
a value the client chose, and refuses the request when that element is missing
or is not an IP address. By default it also refuses a client that did not
arrive over TLS, so a game can treat everything on its relay port as
encrypted. Every refusal is logged with a `[relay][security]` prefix. The game
must firewall its relay port and treat a connection there as relayed only from
a loopback peer. Report vulnerabilities per [SECURITY.md](SECURITY.md).

## Test

    python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
    .venv/bin/pytest -q
    .venv/bin/ruff check src tests

## License

MIT licensed. See [LICENSE](LICENSE).
