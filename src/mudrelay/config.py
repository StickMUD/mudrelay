"""Settings from the environment, validated once at startup.

Anything unusable raises ``ValueError`` with a message that starts with the
variable's name, so ``serve`` refuses to start instead of running degraded.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass

KEYS: tuple[str, ...] = (
    "RELAY_BIND",
    "RELAY_GAME",
    "RELAY_ALLOW_NONLOOPBACK_BIND",
)

DEFAULT_BIND = "127.0.0.1:7710"


@dataclass(frozen=True)
class Settings:
    bind_host: str
    bind_port: int
    game_host: str
    game_port: int
    allow_nonloopback_bind: bool = False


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
    try:
        port = int(port_s)
    except ValueError:
        raise ValueError(f"{name} port must be a number, not {port_s!r}") from None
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
    return Settings(
        bind_host=bind_host,
        bind_port=bind_port,
        game_host=game_host,
        game_port=game_port,
        allow_nonloopback_bind=allow_nonloopback,
    )


def warnings(settings: Settings) -> list[str]:
    out = []
    if not is_loopback(settings.game_host):
        out.append(
            f"RELAY_GAME host {settings.game_host} is not loopback: the stream and the "
            "hand-off would cross a network in the clear, and the game cannot check for a "
            "loopback peer"
        )
    return out
