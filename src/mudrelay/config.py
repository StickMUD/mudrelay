"""Settings from the environment, validated once at startup.

Anything unusable raises ``ValueError`` with a message that starts with the
variable's name, so ``serve`` refuses to start instead of running degraded.
"""

from __future__ import annotations

import ipaddress
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

KEYS: tuple[str, ...] = (
    "RELAY_BIND",
    "RELAY_GAME",
    "RELAY_ALLOW_NONLOOPBACK_BIND",
    "RELAY_TRUSTED_PROXY_HOPS",
    "RELAY_HANDOFF",
    "RELAY_ALLOW_INSECURE",
    "RELAY_PING_INTERVAL",
    "RELAY_PING_TIMEOUT",
    "RELAY_MAX_MESSAGE_BYTES",
    "RELAY_MAX_CONNECTIONS",
    "RELAY_MAX_CONNECTIONS_PER_ADDRESS",
    "RELAY_DENY_ORIGINS",
    "RELAY_COMPRESSION",
)

HANDOFF_MODES = ("proxy-v1", "off")

DEFAULT_BIND = "127.0.0.1:7710"

DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}
HOST_NAME = re.compile(r"[a-z0-9_.-]+")
# A host whose last label is a number is read as IPv4 and rewritten by a browser.
NUMBER_LABEL = re.compile(r"[0-9]+|0x[0-9a-f]*")


@dataclass(frozen=True)
class Settings:
    bind_host: str
    bind_port: int
    game_host: str
    game_port: int
    allow_nonloopback_bind: bool = False
    trusted_proxy_hops: int = 1
    handoff: str = "proxy-v1"
    allow_insecure: bool = False
    ping_interval: float | None = 30.0
    ping_timeout: float = 20.0
    max_message_bytes: int = 65536
    max_connections: int = 500
    max_connections_per_address: int = 8
    deny_origins: frozenset[str] = frozenset()  # lowercased
    compression: bool = False
    unknown_keys: tuple[str, ...] = ()  # RELAY_* names that are not settings


def is_loopback(host: str) -> bool:
    """True for ``localhost`` or a loopback IP literal (IPv4-mapped forms included)."""
    if host == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    return (mapped or addr).is_loopback


def _value(env: Mapping[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def _flag(env: Mapping[str, str], name: str) -> bool:
    raw = _value(env, name)
    if raw in ("", "0"):
        return False
    if raw == "1":
        return True
    raise ValueError(f"{name} must be 0 or 1, not {raw!r}")


def _seconds(env: Mapping[str, str], name: str, default: str, *, zero_ok: bool) -> float:
    raw = _value(env, name) or default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number of seconds, not {raw!r}") from None
    if not math.isfinite(value) or value < 0 or (value == 0 and not zero_ok):
        least = "0 or more" if zero_ok else "more than 0"
        raise ValueError(f"{name} must be {least} seconds, not {raw!r}")
    return value


def _count(env: Mapping[str, str], name: str, default: int) -> int:
    raw = _value(env, name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number, not {raw!r}") from None
    if value < 1:
        raise ValueError(f"{name} must be 1 or more, not {value}")
    return value


def _is_origin(entry: str) -> bool:
    """True if the lowercased ``entry`` is written exactly as a browser sends ``Origin``."""
    if entry == "null":
        return True
    try:
        parts = urlsplit(entry)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname
    if not parts.scheme or not host:
        return False
    if ":" in host:  # an IPv6 literal, from inside the brackets
        try:
            ip = ipaddress.IPv6Address(host)
        except ValueError:
            return False
        if ip.scope_id is not None:
            return False
        if ip.ipv4_mapped:  # a browser writes it in hex; Python in dotted form
            n = int(ip)
            host = f"[::ffff:{n >> 16 & 0xFFFF:x}:{n & 0xFFFF:x}]"
        else:
            host = f"[{ip.compressed}]"
    elif not HOST_NAME.fullmatch(host):
        return False
    elif NUMBER_LABEL.fullmatch(host.removesuffix(".").rpartition(".")[2]):
        try:
            ipaddress.IPv4Address(host)  # only the dotted form a browser sends
        except ValueError:
            return False
    if port is not None and port == DEFAULT_PORTS.get(parts.scheme):
        return False  # a browser leaves the scheme's default port out
    return entry == f"{parts.scheme}://{host}" + ("" if port is None else f":{port}")


def _host_port(name: str, raw: str, *, min_port: int) -> tuple[str, int]:
    """Split ``host:port`` or ``[v6]:port``."""
    if raw.startswith("["):
        host, sep, rest = raw[1:].partition("]")
        if not sep or not rest.startswith(":"):
            raise ValueError(f"{name} must be host:port or [address]:port, not {raw!r}")
        port_s = rest[1:]
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise ValueError(f"{name} brackets must hold an IPv6 address, not {host!r}") from None
    else:
        host, sep, port_s = raw.rpartition(":")
        if not sep:
            raise ValueError(f"{name} must be host:port, not {raw!r}")
        if ":" in host:
            raise ValueError(f"{name} must put an IPv6 address in brackets, as [address]:port, not {raw!r}")
    if not host:
        raise ValueError(f"{name} has no host: {raw!r}")
    if any(c.isspace() for c in host):
        raise ValueError(f"{name} host must not contain whitespace: {raw!r}")
    if not (port_s.isascii() and port_s.isdigit()):
        raise ValueError(f"{name} port must be a number, not {port_s!r}")
    port = int(port_s)
    if not min_port <= port <= 65535:
        raise ValueError(f"{name} port must be {min_port} to 65535, not {port}")
    return host, port


def load(env: Mapping[str, str]) -> Settings:
    game_raw = _value(env, "RELAY_GAME")
    if not game_raw:
        raise ValueError("RELAY_GAME is not set; it is the host:port of the game's relay port")
    game_host, game_port = _host_port("RELAY_GAME", game_raw, min_port=1)
    bind_host, bind_port = _host_port(
        "RELAY_BIND", _value(env, "RELAY_BIND") or DEFAULT_BIND, min_port=0
    )
    allow_nonloopback = _flag(env, "RELAY_ALLOW_NONLOOPBACK_BIND")
    if not is_loopback(bind_host) and not allow_nonloopback:
        raise ValueError(
            f"RELAY_BIND {bind_host} is not a loopback address; the relay belongs behind a "
            "reverse proxy on the same host. Set RELAY_ALLOW_NONLOOPBACK_BIND=1 to bind it anyway"
        )
    hops_raw = _value(env, "RELAY_TRUSTED_PROXY_HOPS") or "1"
    try:
        hops = int(hops_raw)
    except ValueError:
        raise ValueError(
            f"RELAY_TRUSTED_PROXY_HOPS must be a whole number of proxies, not {hops_raw!r}"
        ) from None
    if hops < 0:
        raise ValueError(f"RELAY_TRUSTED_PROXY_HOPS must be 0 or more, not {hops}")
    handoff = _value(env, "RELAY_HANDOFF") or "proxy-v1"
    if handoff not in HANDOFF_MODES:
        raise ValueError(f"RELAY_HANDOFF must be {' or '.join(HANDOFF_MODES)}, not {handoff!r}")
    allow_insecure = _flag(env, "RELAY_ALLOW_INSECURE")
    if hops == 0 and not allow_insecure:
        raise ValueError(
            "RELAY_TRUSTED_PROXY_HOPS=0 is direct mode, which trusts no proxy and so can "
            "never see an encrypted client; it needs RELAY_ALLOW_INSECURE=1"
        )
    deny_origins = set()
    for entry in _value(env, "RELAY_DENY_ORIGINS").split(","):
        origin = entry.strip().lower()
        if origin and not _is_origin(origin):
            raise ValueError(
                f"RELAY_DENY_ORIGINS entry {entry.strip()!r} is not an origin as a browser "
                "sends it; write scheme://host or scheme://host:port, or null, with no path, "
                "a punycode host and no default port such as :443"
            )
        if origin:
            deny_origins.add(origin)
    return Settings(
        bind_host=bind_host,
        bind_port=bind_port,
        game_host=game_host,
        game_port=game_port,
        allow_nonloopback_bind=allow_nonloopback,
        trusted_proxy_hops=hops,
        handoff=handoff,
        allow_insecure=allow_insecure,
        ping_interval=_seconds(env, "RELAY_PING_INTERVAL", "30", zero_ok=True) or None,
        ping_timeout=_seconds(env, "RELAY_PING_TIMEOUT", "20", zero_ok=False),
        max_message_bytes=_count(env, "RELAY_MAX_MESSAGE_BYTES", 65536),
        max_connections=_count(env, "RELAY_MAX_CONNECTIONS", 500),
        max_connections_per_address=_count(env, "RELAY_MAX_CONNECTIONS_PER_ADDRESS", 8),
        deny_origins=frozenset(deny_origins),
        compression=_flag(env, "RELAY_COMPRESSION"),
        unknown_keys=tuple(sorted(k for k in env if k.startswith("RELAY_") and k not in KEYS)),
    )


def warnings(settings: Settings) -> list[str]:
    out = []
    if not is_loopback(settings.game_host):
        out.append(
            f"RELAY_GAME host {settings.game_host} is not loopback: the stream and the "
            "hand-off would cross a network in the clear, and the game cannot check for a "
            "loopback peer"
        )
    if settings.trusted_proxy_hops == 0:
        out.append(
            "RELAY_TRUSTED_PROXY_HOPS=0 (direct mode): forwarding headers are ignored and "
            "the socket peer is taken as the client; for development only"
        )
    if settings.allow_insecure:
        out.append(
            "RELAY_ALLOW_INSECURE=1: clients that did not arrive over TLS are accepted, so a "
            "game must not treat the relay port as encrypted; for development only"
        )
    if settings.handoff == "off":
        out.append(
            "RELAY_HANDOFF=off: the game is not told the client's address, and the game "
            "must not expect a PROXY line"
        )
    for key in settings.unknown_keys:
        out.append(f"{key} is not a mudrelay setting and is ignored; check the spelling")
    return out
