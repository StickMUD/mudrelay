# Security policy

Report vulnerabilities privately through GitHub's "Report a vulnerability" form
on this repository's Security tab. Do not open a public issue. You will get an
acknowledgement within 7 days.

Scope notes: the relay listens on loopback and accepts a client only through a
reverse proxy on the same host. Exposing `RELAY_BIND` beyond loopback (which
needs `RELAY_ALLOW_NONLOOPBACK_BIND=1`) is a misconfiguration, not a
vulnerability in mudrelay.

The client's address is read from `X-Forwarded-For` only when the socket peer is
loopback, and only the element `RELAY_TRUSTED_PROXY_HOPS` from the right: the
hop your own proxy appended. It therefore assumes proxies that *append* to the
header, which both shipped configs do. A proxy that passes the client's header
through untouched lets the client choose its own address; the Apache config
drops the client's header before `mod_proxy` appends the real one, so that
turning `ProxyAddHeaders` off makes the relay refuse clients rather than
believe them. Miscounting the hops is a misconfiguration, not a vulnerability:
too low a count gives every client a proxy's address, and too high a count
lets a client that pads the header choose its own. A request whose header does
not reach the configured position is refused and logged with a
`[relay][security]` prefix, never relayed with the loopback peer's address.

By default the relay refuses any client whose proxy does not report `https` or `wss` in
`X-Forwarded-Proto`, so a game may treat every relayed connection as encrypted.
`RELAY_ALLOW_INSECURE=1` turns that off, for development; a game that relies on
encryption must not run its relay with it on. Behind more than one proxy, the
relay can only know what the adjacent proxy reports; see
[docs/deploy.md](docs/deploy.md#more-than-one-proxy).

The game's relay port is the game's to protect. The hand-off line is a claim
any caller could write, so the game must firewall that port from outside the
host and treat a connection as relayed only when it arrived on that port from a
loopback peer. See [docs/integrating.md](docs/integrating.md).

The stream carries passwords and sign-in tokens. The relay never logs a payload
byte, a request path or a query string, and it detaches the `websockets`
library's logger so that no setting can turn frame logging on. Values taken
from a request, such as `Origin`, are logged through `repr` and truncated, so a
header cannot forge a log line. The shipped proxy configs turn off access
logging for the relay's path, because the proxy would otherwise record the
query string. nginx's error log still quotes the request line of a request it
rejects or cannot forward; the nginx snippet shows how to drop those lines.
Web clients should keep secrets out of the URL in any case.
