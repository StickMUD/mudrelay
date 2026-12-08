import asyncio
import os
import socket
import sys

import pytest

import mudrelay
from mudrelay import cli

from conftest import http_get, unused_port


def test_env_file_parses_comments_export_and_quotes(tmp_path):
    f = tmp_path / "e.env"
    f.write_text('# c\n\nRELAY_GAME=127.0.0.1:4000\nexport A="x y"\nB=\'z\'\nC=ab#c\n')
    assert cli.load_env_file(str(f)) == {
        "RELAY_GAME": "127.0.0.1:4000",
        "A": "x y",
        "B": "z",
        "C": "ab#c",
    }


@pytest.mark.parametrize("cmd", ["serve", "check"])
def test_missing_env_file_is_a_configuration_error(cmd, capsys):
    assert cli.main([cmd, "--env-file", "/nonexistent/mudrelay.env"]) == 2
    err = capsys.readouterr().err
    assert "[relay] configuration error:" in err
    assert "/nonexistent/mudrelay.env" in err


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"mudrelay {mudrelay.__version__}"


def test_a_command_is_required():
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2


def _write_env(tmp_path, text: str) -> str:
    f = tmp_path / "relay.env"
    f.write_text(text)
    return str(f)


@pytest.fixture
def clean_env(monkeypatch):
    for key in [k for k in os.environ if k.startswith("RELAY_")]:
        monkeypatch.delenv(key)


async def test_check_ok(tmp_path, capsys, game, clean_env):
    env_file = _write_env(tmp_path, f"RELAY_GAME=127.0.0.1:{game.port}\n")
    assert await asyncio.to_thread(cli.main, ["check", "--env-file", env_file]) == 0
    out = capsys.readouterr().out
    assert "RELAY_BIND: 127.0.0.1:7710" in out
    assert f"RELAY_GAME: 127.0.0.1:{game.port}" in out
    assert f"game at 127.0.0.1:{game.port}: ok" in out
    assert "RELAY_TRUSTED_PROXY_HOPS: 1" in out
    assert "RELAY_HANDOFF: proxy-v1" in out
    assert "RELAY_ALLOW_INSECURE: 0" in out
    assert "RELAY_PING_INTERVAL: 30" in out
    assert "RELAY_PING_TIMEOUT: 20" in out
    assert "RELAY_MAX_MESSAGE_BYTES: 65536" in out
    assert "RELAY_MAX_CONNECTIONS: 500" in out
    assert "RELAY_MAX_CONNECTIONS_PER_ADDRESS: 8" in out
    assert "RELAY_DENY_ORIGINS: -" in out
    assert "RELAY_COMPRESSION: 0" in out
    conn = await game.next_conn()
    await asyncio.wait_for(conn.closed.wait(), 2)
    assert conn.received == b""


async def test_check_game_down(tmp_path, capsys, clean_env):
    port = unused_port()
    env_file = _write_env(tmp_path, f"RELAY_GAME=127.0.0.1:{port}\n")
    assert await asyncio.to_thread(cli.main, ["check", "--env-file", env_file]) == 1
    assert f"game at 127.0.0.1:{port}: unreachable" in capsys.readouterr().out


async def test_check_warns(tmp_path, capsys, clean_env):
    env_file = _write_env(tmp_path, "RELAY_GAME=192.0.2.5:4000\n")
    assert await asyncio.to_thread(cli.main, ["check", "--env-file", env_file]) == 1
    assert "  WARNING:" in capsys.readouterr().out


@pytest.mark.parametrize("cmd", ["serve", "check"])
def test_check_and_serve_reject_bad_config(cmd, tmp_path, capsys, clean_env):
    env_file = _write_env(tmp_path, "RELAY_GAME=nope\n")
    assert cli.main([cmd, "--env-file", env_file]) == 2
    assert "[relay] configuration error: RELAY_GAME" in capsys.readouterr().err


async def test_environment_beats_env_file(tmp_path, capsys, game, clean_env, monkeypatch):
    env_file = _write_env(tmp_path, "RELAY_GAME=127.0.0.1:4000\n")
    monkeypatch.setenv("RELAY_GAME", f"127.0.0.1:{game.port}")
    await asyncio.to_thread(cli.main, ["check", "--env-file", env_file])
    assert f"RELAY_GAME: 127.0.0.1:{game.port}" in capsys.readouterr().out


async def test_serve_listens_and_reports_the_real_port(game, spawn_relay):
    _, port = await spawn_relay({"RELAY_BIND": "127.0.0.1:0", "RELAY_GAME": f"127.0.0.1:{game.port}"})
    status, _, _ = await http_get(port, "/healthz")
    assert status == 200


async def test_serve_bind_flag_overrides(game, spawn_relay):
    _, port = await spawn_relay(
        {"RELAY_BIND": "127.0.0.1:1", "RELAY_GAME": f"127.0.0.1:{game.port}"},
        args=("--bind", "127.0.0.1:0"),
    )
    assert port != 1
    status, _, _ = await http_get(port, "/healthz")
    assert status == 200


async def test_serve_on_a_port_in_use_says_so_without_a_traceback(game):
    taken = socket.socket()
    taken.bind(("127.0.0.1", 0))
    taken.listen()
    port = taken.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("RELAY_")}
    env.update(RELAY_BIND=f"127.0.0.1:{port}", RELAY_GAME=f"127.0.0.1:{game.port}")
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "mudrelay.cli", "serve",
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        async with asyncio.timeout(10):
            _, err = await proc.communicate()
    finally:
        taken.close()
    assert proc.returncode == 1
    assert err.decode().splitlines() == [
        f"[relay] cannot listen on 127.0.0.1:{port}: Address already in use"
    ]
