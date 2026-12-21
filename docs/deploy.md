# Deploying mudrelay

A long-lived loopback listener managed by **systemd**, fronted by **nginx** or
**Apache** terminating TLS via **certbot**. The proxy forwards WebSocket
upgrades on `/ws` to `127.0.0.1:7710`, and the relay connects to one reserved
port of the game over loopback.

```text
browser / app --wss--> nginx or Apache (mud.example:443) --/ws--> 127.0.0.1:7710 (mudrelay) --TCP--> 127.0.0.1:4000 (game's relay port)
```

## 1. Install

Create an unprivileged user for the relay and install the package as that user:

```bash
sudo adduser --system --group --home /home/mudrelay mudrelay
sudo -u mudrelay -H pipx install mudrelay
```

Requirements: a Linux or other POSIX host, Python 3.11+ and the `websockets`
package, which `pipx` installs with it. `pipx` itself must be installed
system-wide (`sudo apt install pipx`) for the `sudo -u` invocation to find it.
(`pip install --user` is refused on Debian 12+ and Ubuntu 23.04+, whose system
Python is externally managed.)

That install puts the entry point at `/home/mudrelay/.local/bin/mudrelay`, which
is where the shipped systemd unit expects it. It is usually on
no one's `PATH`, so every later command in this guide either runs as root or
names that path in full.

The relay keeps no state, so there is no data directory to provision.

### Get the support files

`.env.example` and everything under `deploy/` are **not** installed by the
package: `pipx` and `pip` ship only the Python code and the `mudrelay` entry
point. Every `sudo cp` below copies from a checkout of the source repository,
so fetch one now, as your own admin user:

```bash
git clone https://github.com/StickMUD/mudrelay.git ~/mudrelay-src
cd ~/mudrelay-src
# Match the support files to the version pipx installed -- main may be ahead.
git checkout "v$(sudo -u mudrelay /home/mudrelay/.local/bin/mudrelay --version | cut -d' ' -f2)"
```

If you installed from the repository rather than from PyPI, check out the
commit you installed instead, which is `main` if you installed it just now:
the version it reports may not have a tag yet.

No git? Download and unpack the tarball instead:

```bash
ver="$(sudo -u mudrelay /home/mudrelay/.local/bin/mudrelay --version | cut -d' ' -f2)"
curl -fsSL "https://github.com/StickMUD/mudrelay/archive/refs/tags/v${ver}.tar.gz" \
  | tar xz -C ~ && cd ~/"mudrelay-${ver}"
```

Run the rest of this guide from that directory. Nothing on the host depends on
it afterwards, so you can delete it once the relay is up.

## 2. Reserve the game's relay port

The relay connects to one port of the game that is used for nothing else, and
the game treats a connection on that port from a loopback peer as relayed:
it reads the [hand-off line](protocol.md#games) first. What the game has to
do is in [integrating.md](integrating.md).

That port must not be reachable from outside the host. Anyone who can reach it
can write a hand-off line and claim any address. Best is to have the game
listen on it on loopback only. If the game cannot bind one port to loopback,
block the port at the firewall for everything but loopback. With `nftables`,
for a relay port of 4000:

```bash
sudo nft insert rule inet filter input iifname != "lo" tcp dport 4000 drop
```

`insert` puts the rule ahead of any `accept` already in the chain. A rule added
this way lasts until the next reboot; add the same rule to your saved ruleset
(`/etc/nftables.conf` on Debian) to keep it.

or with `ufw`, which already allows loopback traffic. `ufw` applies the first
rule that matches, so delete any existing `allow` rule for the port first
(`sudo ufw status numbered` lists them):

```bash
sudo ufw deny 4000/tcp
```

The game's own check (the port *and* a loopback peer, point 1 of the
[contract](integrating.md#the-contract)) is the first line of defence; the
firewall is the second.

## 3. Configure the environment

```bash
sudo mkdir -p /etc/mudrelay
sudo cp .env.example /etc/mudrelay/.env
sudo chown root:mudrelay /etc/mudrelay/.env && sudo chmod 640 /etc/mudrelay/.env
sudoedit /etc/mudrelay/.env
```

Set, at minimum:

- `RELAY_GAME=127.0.0.1:4000`, the game's relay port from step 2.

The defaults suit the shipped proxy configs: the relay listens on
`127.0.0.1:7710`, trusts one proxy (`RELAY_TRUSTED_PROXY_HOPS=1`), and refuses
clients that did not arrive over TLS. Every setting is described in
`.env.example` and in the [README](../README.md#configuration).

Check the file before starting anything:

```bash
sudo -u mudrelay /home/mudrelay/.local/bin/mudrelay check --env-file /etc/mudrelay/.env
```

`mudrelay check` prints the effective settings, then opens a TCP connection to
`RELAY_GAME` and closes it without sending anything (the game sees a relayed
connection that ends before any line, which it treats as a probe). It warns
about:

- a `RELAY_GAME` host that is not loopback: the stream and the hand-off would
  cross a network in the clear, and the game could no longer check for a
  loopback peer;
- `RELAY_TRUSTED_PROXY_HOPS=0` and `RELAY_ALLOW_INSECURE=1`, which are for
  development only;
- `RELAY_HANDOFF=off`, which the game has to agree with;
- a `RELAY_*` variable that is not a setting, usually a misspelling.

It exits 0 when clean, 1 when it printed a warning or the game did not answer,
and 2 on a configuration the relay would refuse to start on, so it is usable
from a monitoring script.

## 4. Install the systemd unit

```bash
sudo cp deploy/mudrelay.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mudrelay
systemctl status mudrelay
journalctl -u mudrelay -f
```

A configuration the relay refuses to start on shows as `failed` in
`systemctl status`, and `journalctl -u mudrelay` carries the
`[relay] configuration error: ...` line naming the variable.

The shipped unit sets `TimeoutStopSec=60s`. On stop the relay closes every
WebSocket with `1001`, then gives clients and the game time to finish: at most
twice `RELAY_PING_TIMEOUT` plus 5 seconds, which is 45 seconds with the
defaults. If you raise `RELAY_PING_TIMEOUT`, raise `TimeoutStopSec` to match, or
systemd kills the relay before the game has taken what clients sent last.

> The shipped unit runs `ExecStart=/home/mudrelay/.local/bin/mudrelay serve`,
> which is where `pipx` puts the entry point for a home under
> `/home`. It sets `ProtectHome=read-only` so systemd can still execute it; if
> you installed somewhere outside `/home`, point `ExecStart` there and tighten
> to `ProtectHome=yes`.

## 5. Add the reverse proxy and TLS

Use whichever of the two sections below matches your web server. Skip the other
one. Both assume mud.example already serves HTTPS. If it does not, run the
section's `certbot` command first, so that certbot creates the HTTPS server
block or vhost the snippet goes into.

Both send the relay two headers it relies on. `X-Forwarded-For` has the
client's address appended by the proxy; the relay reads the element
`RELAY_TRUSTED_PROXY_HOPS` from the right and refuses a request that does not
have one. `X-Forwarded-Proto` says whether the client used TLS; the relay
refuses a request where it does not say `https` or `wss`. Both are written by
the proxy, so a value a client sent is never believed.

### nginx

Install the shipped `/ws` location block as an nginx snippet:

```bash
sudo mkdir -p /etc/nginx/snippets
sudo cp deploy/nginx/mudrelay.conf /etc/nginx/snippets/mudrelay.conf
```

Then define the upgrade map and the rate-limit zone once at `http{}` scope, and
include the snippet from the HTTPS `server { }` block that serves mud.example,
the same block certbot manages:

```nginx
# http { } scope, e.g. /etc/nginx/conf.d/mudrelay.conf
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}
limit_req_zone $binary_remote_addr zone=relay:10m rate=30r/m;
```

```nginx
# inside the mud.example server { } block that listens on 443
include snippets/mudrelay.conf;
```

Then obtain or renew TLS and reload:

```bash
sudo certbot --nginx -d mud.example
sudo nginx -t && sudo systemctl reload nginx
```

nginx (as of 1.31) cannot carry a WebSocket over HTTP/2. With HTTP/2 enabled
(`http2 on`, or `http2` on the `listen` line before nginx 1.25.1), browsers
still connect over HTTP/1.1, but a client that offers `h2`, gets it, and does
not fall back to HTTP/1.1 fails before its handshake reaches the relay. Such a
client has to offer only `http/1.1`; see
[protocol.md](protocol.md#http-version).

### Apache

Apache 2.4.47 or later. These directives go **inside** the HTTPS
`<VirtualHost *:443>` that serves mud.example, the block certbot manages,
typically `/etc/apache2/sites-available/mud.example-le-ssl.conf`. Find it with
`sudo apache2ctl -S`:

```apache
ProxyAddHeaders On
<LocationMatch "^/ws">
    RequestHeader unset X-Forwarded-For
    RequestHeader set X-Forwarded-Proto "expr=%{REQUEST_SCHEME}"
</LocationMatch>
ProxyPass /ws http://127.0.0.1:7710/ws upgrade=websocket timeout=3600
SetEnvIf Request_URI "^/ws" relay_nolog
```

`ProxyAddHeaders On` is `mod_proxy`'s default, and it is what appends the
client's real address to `X-Forwarded-For`. Turning it `Off`, a common privacy
hardening, stops Apache adding it, and Apache then passes on whatever
`X-Forwarded-For` the client sent: the client would choose the address the game
sees. The `RequestHeader unset` line drops the client's header first, so the only
address is the one Apache appends, and with `Off` the relay finds none and
refuses every client instead. The `X-Forwarded-Proto` line reports the scheme
the client actually used and replaces any value the client sent. Both sit in a
`<LocationMatch "^/ws">` block, which also covers a second instance at
`/ws-test`, so other applications on the vhost are unaffected.

Also keep these requests out of the access log. Web clients may carry a sign-in
token in the query string, and the vhost's `CustomLog` records the request line
in full. Amend the vhost's existing `CustomLog` rather than adding a second one:

```apache
CustomLog /var/log/apache2/mud.example-access.log combined env=!relay_nolog
```

Enable the modules once, then validate and reload:

```bash
sudo a2enmod proxy proxy_http proxy_wstunnel headers setenvif
sudo certbot --apache -d mud.example
sudo apache2ctl configtest && sudo systemctl reload apache2
```

If HTTP/2 is enabled for the vhost (`Protocols h2 http/1.1`, in the vhost or
server-wide), also add `H2WebSockets on` inside it (Apache 2.4.58 or later).
Browsers fall back to HTTP/1.1 without it, but a client that offers `h2`, gets
it, and does not fall back fails before its handshake reaches the relay. With
it on, Apache turns a WebSocket over HTTP/2 into an HTTP/1.1 one for the
relay, so the lines above work unchanged. It helps only clients that support
RFC 8441; one that offers `h2` without it must still offer only `http/1.1`.
A build without that support fails `apache2ctl configtest` with "HTTP/2
WebSockets are not supported on this platform". There, leave the line out,
and either drop `h2` from the vhost's `Protocols` or have such clients offer
only `http/1.1`.

Apache has no built-in limit on the rate of new connections, as nginx's
`limit_req` provides. Add `mod_qos` or `mod_evasive` if you want one; the
relay's own caps are the backstop either way.

[`../deploy/apache/mudrelay.conf`](../deploy/apache/mudrelay.conf) is the same
snippet with commentary. Do not `Include` it as a vhost of its own.

### More than one proxy

If something else sits in front of nginx or Apache (a CDN, a load balancer, a
second proxy), the relay can only know what the proxy next to it tells it.
Then:

- set `RELAY_TRUSTED_PROXY_HOPS` to the number of proxies that append to
  `X-Forwarded-For`, counting exactly. Too low and every client gets a proxy's
  address; too high and the relay reads an element the client wrote;
- on Apache, remove the `RequestHeader unset X-Forwarded-For` line, which would
  also drop the outer proxy's hop;
- make the outermost proxy refuse plain HTTP, so every client arrived over TLS;
- have the inner proxy pass the outer proxy's `X-Forwarded-Proto` through
  instead of writing its own `$scheme`, which would say `http` for the leg
  between the two;
- have the inner proxy accept connections only from the outer one. A client
  that reaches the inner proxy directly can put any address at the position
  the relay reads, and any scheme in `X-Forwarded-Proto`.

The relay cannot verify any of this, just as it cannot verify the hop count.

### The proxy must be on the same host

With a proxy configured, the relay believes forwarding headers only from a
loopback peer, and refuses everything else. A proxy in another container or on
another host is therefore not supported in this release.
`RELAY_ALLOW_NONLOOPBACK_BIND` exists for direct mode
(`RELAY_TRUSTED_PROXY_HOPS=0`) only, for example to test from another device on
a LAN.

## 6. Verify

```bash
sudo -u mudrelay /home/mudrelay/.local/bin/mudrelay check --env-file /etc/mudrelay/.env
curl -fsS http://127.0.0.1:7710/healthz       # loopback, on the server
```

`/healthz` answers `{"ok": true}` while the relay is running. It does not
contact the game; `mudrelay check` does that. The health check is served by
the relay, not proxied under `/ws`, so it is reachable only on the server.

Then connect a web client to `wss://mud.example/ws`. The journal shows one
`[relay] connect` line, and one `[relay] disconnect` line with a reason when
the connection ends. The game should see the client's real address, not
`127.0.0.1`.

| Symptom | Check |
|---------|-------|
| Every client is refused; `[relay][security] refused: no X-Forwarded-For address from the proxy` | The proxy is not adding the header. On Apache, `ProxyAddHeaders` must be `On`. |
| `[relay][security] refused: no X-Forwarded-Proto from the proxy` | The proxy block is missing its `X-Forwarded-Proto` line (`proxy_set_header` in nginx, `RequestHeader set` in Apache). |
| `[relay][security] refused: X-Forwarded-Proto is 'http', not https or wss` | The proxy block is in a plain-HTTP server or vhost, or an inner proxy writes its own scheme (see "More than one proxy"). |
| `[relay][security] refused: peer ... is not loopback` | Something other than a proxy on this host reached the relay. |
| Browsers connect, but another client fails with no `[relay]` line at all | Likely the client offered `h2` in ALPN, the proxy chose it, and the client does not fall back to HTTP/1.1. `openssl s_client -connect mud.example:443 -alpn h2,http/1.1` printing `ALPN protocol: h2` confirms the proxy side. If the client supports RFC 8441 and the proxy is Apache 2.4.58 or later, add `H2WebSockets on` (see "Apache"). Otherwise, on any proxy, the client must offer only `http/1.1` ([protocol.md](protocol.md#http-version)). |
| Clients close with `1011 game unreachable` | The game is down, or `RELAY_GAME` names the wrong port. `mudrelay check` tests it. |
| Clients connect, then the game closes them at once | The game expects a different hand-off setting from the relay's `RELAY_HANDOFF`, or rejects the line. See [integrating.md](integrating.md). |

## Restarts and players

- **Restarting the relay** closes every web connection with `1001`. The game
  sees each relayed connection close, as it would for any dropped player.
  Players on other ports are unaffected. Web clients reconnect when they choose
  to.
- **Restarting the game** closes every web connection with `1000`, as the game
  closes them. Until the game listens again, new web connections close with
  `1011 game unreachable`. The relay keeps running and needs no restart.
- **Reloading the proxy** (`systemctl reload`) normally leaves open connections
  in place. A full restart of the proxy drops them without a close frame, which
  a browser reports as `1006`.

## A second instance

To relay to a second game, or to a test port of the same one, run a second
relay with its own env file and listener port:

```bash
sudo cp -p /etc/mudrelay/.env /etc/mudrelay/test.env   # then set RELAY_BIND=127.0.0.1:7711 and RELAY_GAME
sudo sed 's|/etc/mudrelay/.env|/etc/mudrelay/test.env|; s|SyslogIdentifier=mudrelay|SyslogIdentifier=mudrelay-test|' \
  /etc/systemd/system/mudrelay.service | sudo tee /etc/systemd/system/mudrelay-test.service
sudo systemctl daemon-reload && sudo systemctl enable --now mudrelay-test
```

Then proxy a second path to it: in nginx, a copy of the location block as
`location /ws-test` with `proxy_pass http://127.0.0.1:7711`; in Apache, a second
`ProxyPass /ws-test ...` placed **above** the `/ws` line, since Apache matches
prefixes in the order written. The Apache snippet's notes show the line.
