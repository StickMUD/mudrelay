"""``mudrelay`` command line: serve, check."""

from __future__ import annotations

import argparse
import sys

from . import __version__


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


def _not_implemented(args: argparse.Namespace) -> int:
    try:
        _read_env_file(args)
    except ValueError as exc:
        print(f"[relay] configuration error: {exc}", file=sys.stderr)
        return 2
    print("[relay] not implemented yet", file=sys.stderr)
    return 1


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
    s.set_defaults(func=_not_implemented)

    c = sub.add_parser("check", help="validate configuration and confirm the game port answers")
    c.add_argument("--env-file", help="KEY=VALUE file to load (values already in the environment win)")
    c.set_defaults(func=_not_implemented)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
