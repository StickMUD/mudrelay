import pytest

from mudrelay import config


def test_defaults():
    s = config.load({"RELAY_GAME": "127.0.0.1:4000"})
    assert (s.bind_host, s.bind_port, s.game_host, s.game_port) == (
        "127.0.0.1",
        7710,
        "127.0.0.1",
        4000,
    )


@pytest.mark.parametrize(
    "env,expect",
    [
        ({"RELAY_GAME": "[::1]:4000"}, ("game_host", "::1")),
        ({"RELAY_GAME": "localhost:4000"}, ("game_host", "localhost")),
        ({"RELAY_GAME": "  127.0.0.1:4000  "}, ("game_port", 4000)),
        ({"RELAY_GAME": "g:1", "RELAY_BIND": "[::1]:0"}, ("bind_host", "::1")),
        (
            {
                "RELAY_GAME": "g:1",
                "RELAY_BIND": "0.0.0.0:7710",
                "RELAY_ALLOW_NONLOOPBACK_BIND": "1",
            },
            ("bind_host", "0.0.0.0"),
        ),
    ],
)
def test_accepted_forms(env, expect):
    assert getattr(config.load(env), expect[0]) == expect[1]


@pytest.mark.parametrize(
    "env,names",
    [
        ({}, "RELAY_GAME"),
        ({"RELAY_GAME": "4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:0"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:65536"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:abc"}, "RELAY_GAME"),
        ({"RELAY_GAME": "::1:4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "[::gg]:4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "[127.0.0.1]:4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "g:1", "RELAY_BIND": "[nope]:0"}, "RELAY_BIND"),
        ({"RELAY_GAME": "g:1", "RELAY_BIND": "127.0.0.1:x"}, "RELAY_BIND"),
        ({"RELAY_GAME": "g:1", "RELAY_BIND": "0.0.0.0:7710"}, "RELAY_ALLOW_NONLOOPBACK_BIND"),
        ({"RELAY_GAME": "g:1", "RELAY_ALLOW_NONLOOPBACK_BIND": "yes"}, "RELAY_ALLOW_NONLOOPBACK_BIND"),
    ],
)
def test_refused_forms(env, names):
    with pytest.raises(ValueError, match=names):
        config.load(env)


def test_remote_game_host_is_a_warning_not_an_error():
    warnings = config.warnings(config.load({"RELAY_GAME": "192.0.2.5:4000"}))
    assert any("RELAY_GAME" in w for w in warnings)
    assert config.warnings(config.load({"RELAY_GAME": "127.0.0.1:4000"})) == []
