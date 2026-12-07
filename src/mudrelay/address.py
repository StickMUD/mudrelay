"""Who connected: the client's address and whether its side was encrypted.

Forwarding headers are hearsay from whoever sent them. They are believed only
from a loopback peer (the reverse proxy on this host), and within
``X-Forwarded-For`` only the element ``hops`` from the right: each appending
proxy adds the address it saw to the right, so everything further left is
whatever the client chose to send. Empty elements are skipped before counting:
a trusted proxy always appends a non-empty address, so an empty element can only
sit in the client's part and skipping it cannot move the trusted position.
Anything that does not match that shape is refused. There is no fallback to
``X-Real-IP`` or to the peer address.

Encryption comes from the last value of the last ``X-Forwarded-Proto`` line,
which the adjacent proxy wrote, whatever ``hops`` is. With several proxies the
operator must make the inner one pass the edge's scheme through.

With ``hops`` 0 (direct mode, for development) no header is believed: the
socket peer is the client, and the connection counts as not encrypted.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass

from .config import is_loopback

Address = ipaddress.IPv4Address | ipaddress.IPv6Address

ENCRYPTED_SCHEMES = ("https", "wss")


class Refused(Exception):
    """The client could not be identified.

    Every request-derived value in the message goes through ``_show`` (repr,
    cut to 64 characters), so ``str()`` is safe to log.
    """


class NotEncrypted(Refused):
    """The client did not arrive over TLS and insecure clients are not allowed."""


@dataclass(frozen=True)
class Client:
    address: Address
    encrypted: bool


def _show(value: str) -> str:
    return repr(value[:64])


def _parse(value: str) -> Address | None:
    """A bare IP literal, IPv4-mapped IPv6 converted to IPv4; None otherwise."""
    if "%" in value:  # zone ids name an interface on the proxy, not a client
        return None
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return None
    mapped = getattr(addr, "ipv4_mapped", None)
    return mapped or addr


def cap_key(address: Address) -> str:
    """What the per-address cap counts: the address for IPv4, its /64 for IPv6.

    One IPv6 subscriber usually holds a whole /64, so counting single addresses
    would not cap anyone.
    """
    if address.version == 4:
        return str(address)
    return str(ipaddress.IPv6Network((address, 64), strict=False))


def resolve(
    peer: str,
    forwarded_for: Sequence[str],
    forwarded_proto: Sequence[str],
    *,
    hops: int,
    allow_insecure: bool,
) -> Client:
    if hops == 0:
        # Direct mode: no proxy is trusted, the socket peer is the client, and
        # nothing says the client's side was encrypted.
        if not allow_insecure:  # config.load refuses this too; kept for direct callers
            raise NotEncrypted("direct mode (RELAY_TRUSTED_PROXY_HOPS=0) needs RELAY_ALLOW_INSECURE=1")
        # The socket reports a link-local peer with its interface; that zone is
        # ours, not the client's.
        addr = _parse(peer.partition("%")[0])
        if addr is None:
            raise Refused(f"peer address {_show(peer)} is not an IP address")
        return Client(addr, encrypted=False)

    if not is_loopback(peer):
        raise Refused(f"peer {_show(peer)} is not loopback, so it is not the trusted proxy")
    parts = [p.strip() for line in forwarded_for for p in line.split(",") if p.strip()]
    if not parts:
        raise Refused("no X-Forwarded-For address from the proxy")
    if len(parts) < hops:
        raise Refused(
            f"X-Forwarded-For has {len(parts)} element(s), RELAY_TRUSTED_PROXY_HOPS={hops}"
        )
    claimed = parts[-hops]
    addr = _parse(claimed)
    if addr is None:
        raise Refused(
            f"X-Forwarded-For element {hops} from the right is not an IP address: "
            f"{_show(claimed)}"
        )

    scheme = forwarded_proto[-1].split(",")[-1].strip() if forwarded_proto else None
    encrypted = scheme is not None and scheme.lower() in ENCRYPTED_SCHEMES
    if not encrypted and not allow_insecure:
        if scheme is None:
            raise NotEncrypted("no X-Forwarded-Proto from the proxy")
        raise NotEncrypted(f"X-Forwarded-Proto is {_show(scheme)}, not https or wss")
    return Client(addr, encrypted=encrypted)
