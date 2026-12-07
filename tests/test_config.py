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


def test_address_and_handoff_defaults():
    s = config.load({"RELAY_GAME": "127.0.0.1:4000"})
    assert (s.trusted_proxy_hops, s.handoff, s.allow_insecure) == (1, "proxy-v1", False)


@pytest.mark.parametrize("value", ["-1", "1.5", "x"])
def test_bad_hop_count(value):
    with pytest.raises(ValueError, match="RELAY_TRUSTED_PROXY_HOPS"):
        config.load({"RELAY_GAME": "g:1", "RELAY_TRUSTED_PROXY_HOPS": value})


def test_unknown_handoff_mode():
    with pytest.raises(ValueError, match="RELAY_HANDOFF"):
        config.load({"RELAY_GAME": "g:1", "RELAY_HANDOFF": "proxyv2"})


def test_direct_mode_needs_the_insecure_switch():
    with pytest.raises(ValueError) as exc:
        config.load({"RELAY_GAME": "g:1", "RELAY_TRUSTED_PROXY_HOPS": "0"})
    assert "RELAY_TRUSTED_PROXY_HOPS" in str(exc.value)
    assert "RELAY_ALLOW_INSECURE" in str(exc.value)
    s = config.load(
        {"RELAY_GAME": "g:1", "RELAY_TRUSTED_PROXY_HOPS": "0", "RELAY_ALLOW_INSECURE": "1"}
    )
    assert s.trusted_proxy_hops == 0


@pytest.mark.parametrize(
    "env,name",
    [
        ({"RELAY_ALLOW_INSECURE": "1"}, "RELAY_ALLOW_INSECURE"),
        ({"RELAY_HANDOFF": "off"}, "RELAY_HANDOFF"),
        ({"RELAY_TRUSTED_PROXY_HOPS": "0", "RELAY_ALLOW_INSECURE": "1"}, "RELAY_TRUSTED_PROXY_HOPS"),
    ],
)
def test_risky_settings_warn(env, name):
    warnings = config.warnings(config.load({"RELAY_GAME": "127.0.0.1:4000", **env}))
    assert sum(name in w.split(" ", 1)[0] for w in warnings) == 1


def test_ping_defaults():
    s = config.load({"RELAY_GAME": "127.0.0.1:4000"})
    assert (s.ping_interval, s.ping_timeout) == (30.0, 20.0)


def test_ping_interval_zero_turns_pings_off():
    s = config.load({"RELAY_GAME": "g:1", "RELAY_PING_INTERVAL": "0"})
    assert s.ping_interval is None


def test_fractional_ping_settings():
    s = config.load({"RELAY_GAME": "g:1", "RELAY_PING_INTERVAL": "0.2", "RELAY_PING_TIMEOUT": "0.5"})
    assert (s.ping_interval, s.ping_timeout) == (0.2, 0.5)


@pytest.mark.parametrize(
    "name,value",
    [
        ("RELAY_PING_INTERVAL", "-1"),
        ("RELAY_PING_INTERVAL", "x"),
        ("RELAY_PING_INTERVAL", "inf"),
        ("RELAY_PING_TIMEOUT", "0"),
        ("RELAY_PING_TIMEOUT", "x"),
        ("RELAY_PING_TIMEOUT", "nan"),
    ],
)
def test_bad_ping_settings(name, value):
    with pytest.raises(ValueError, match=name):
        config.load({"RELAY_GAME": "g:1", name: value})
