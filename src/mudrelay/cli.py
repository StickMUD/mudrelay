"""``mudrelay`` command line: serve, check."""

from __future__ import annotations

import argparse
import asyncio
import os
import socket
import sys

from . import __version__, config, server


def load_env_file(path: str) -> dict[str, str]:
    """Parse a KEY=VALUE file (comments, blank lines, ``export``, quotes)."""
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            out[key.strip()] = value
    return out


def _read_env_file(args: argparse.Namespace) -> dict[str, str]:
    """The ``--env-file`` contents, or {} when none was given.

    Raises ``ValueError`` when the file cannot be opened at all, so that it is
    reported like any other configuration error.
    """
    if not args.env_file:
        return {}
    try:
        return load_env_file(args.env_file)
    except OSError as exc:
        raise ValueError(f"cannot read --env-file {args.env_file}: {exc}") from None


def _settings(args: argparse.Namespace) -> config.Settings:
    """Settings from the env file overlaid by the environment (the environment wins)."""
    env = {**_read_env_file(args), **os.environ}
    if getattr(args, "bind", None):
        env["RELAY_BIND"] = args.bind
    return config.load(env)


def _host_port(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def serve(args: argparse.Namespace) -> int:
    try:
        settings = _settings(args)
    except ValueError as exc:
        print(f"[relay] configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        asyncio.run(server.run(settings))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        # Only listening fails this way: the port is taken, the address is not
        # on this host, or the port needs privileges.
        reason = os.strerror(exc.errno) if exc.errno else str(exc)
        where = _host_port(settings.bind_host, settings.bind_port)
        print(f"[relay] cannot listen on {where}: {reason}", file=sys.stderr)
        return 1
    return 0


def check(args: argparse.Namespace) -> int:
    try:
        settings = _settings(args)
    except ValueError as exc:
        print(f"[relay] configuration error: {exc}", file=sys.stderr)
        return 2
    print(f"RELAY_BIND: {_host_port(settings.bind_host, settings.bind_port)}")
    print(f"RELAY_GAME: {_host_port(settings.game_host, settings.game_port)}")
    print(f"RELAY_ALLOW_NONLOOPBACK_BIND: {int(settings.allow_nonloopback_bind)}")
    print(f"RELAY_TRUSTED_PROXY_HOPS: {settings.trusted_proxy_hops}")
    print(f"RELAY_HANDOFF: {settings.handoff}")
    print(f"RELAY_ALLOW_INSECURE: {int(settings.allow_insecure)}")
    print(f"RELAY_PING_INTERVAL: {settings.ping_interval or 0:g}")
    print(f"RELAY_PING_TIMEOUT: {settings.ping_timeout:g}")
    print(f"RELAY_MAX_MESSAGE_BYTES: {settings.max_message_bytes}")
    print(f"RELAY_MAX_CONNECTIONS: {settings.max_connections}")
    print(f"RELAY_MAX_CONNECTIONS_PER_ADDRESS: {settings.max_connections_per_address}")
    print(f"RELAY_DENY_ORIGINS: {','.join(sorted(settings.deny_origins)) or '-'}")
    print(f"RELAY_COMPRESSION: {int(settings.compression)}")
    warnings = config.warnings(settings)
    for warning in warnings:
        print(f"  WARNING: {warning}")
    game = _host_port(settings.game_host, settings.game_port)
    try:
        # Connect and close without sending: the game sees a relay-port
        # connection that ends before any hand-off, which it treats as a probe.
        socket.create_connection((settings.game_host, settings.game_port), timeout=3).close()
    except OSError as exc:
        print(f"game at {game}: unreachable ({type(exc).__name__})")
        return 1
    print(f"game at {game}: ok")
    return 1 if warnings else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="mudrelay",
        description="WebSocket relay that carries a telnet MUD's byte stream to browser clients",
    )
    ap.add_argument("--version", action="version", version=f"mudrelay {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the loopback listener")
    s.add_argument("--env-file", help="KEY=VALUE file to load (values already in the environment win)")
    s.add_argument("--bind", help="host:port to listen on (default RELAY_BIND or 127.0.0.1:7710)")
    s.set_defaults(func=serve)

    c = sub.add_parser("check", help="validate configuration and confirm the game port answers")
    c.add_argument("--env-file", help="KEY=VALUE file to load (values already in the environment win)")
    c.set_defaults(func=check)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
