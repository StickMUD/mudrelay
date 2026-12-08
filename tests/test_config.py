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
        ({"RELAY_GAME": "localhost :4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "local host:4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:4_000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:+4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host: 4000"}, "RELAY_GAME"),
        ({"RELAY_GAME": "host:\u0664\u0660\u0660\u0660"}, "RELAY_GAME"),
        ({"RELAY_GAME": "g:1", "RELAY_BIND": "127.0.0.1:+0"}, "RELAY_BIND"),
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


def test_limit_defaults():
    s = config.load({"RELAY_GAME": "g:1"})
    assert (
        s.max_message_bytes,
        s.max_connections,
        s.max_connections_per_address,
        s.deny_origins,
        s.compression,
    ) == (65536, 500, 8, frozenset(), False)


@pytest.mark.parametrize(
    "name", ["RELAY_MAX_MESSAGE_BYTES", "RELAY_MAX_CONNECTIONS", "RELAY_MAX_CONNECTIONS_PER_ADDRESS"]
)
@pytest.mark.parametrize("value", ["0", "-1", "x"])
def test_bad_caps(name, value):
    with pytest.raises(ValueError, match=name):
        config.load({"RELAY_GAME": "g:1", name: value})


@pytest.mark.parametrize(
    "entry",
    [
        "https://evil.example/",
        "https://evil.example/path",
        "https://evil.example?x=1",
        "https://user@evil.example",
        "evil.example",
        "https://",
        "*",
        "https://evil.example:",
        "https://evil.example:abc",
        "https://evil.example:80:80",
        "https://evil.example:99999",
        "https://:8080",
        "https://[::1",
        "https://evil .example",
        "https://evil.example:443",
        "http://evil.example:80",
        "https://b\u00fccher.example",
        "http://[0:0::1]",
        "https://*.example.com",
        "http://[::ffff:127.0.0.1]",
        "http://[fe80::1%25eth0]",
        "http://127.0.0.1.",
        "http://127.1",
        "http://0x7f.1",
        "http://foo.123",
        "http://ex%41mple.com",
        "http://a\\b",
    ],
)
def test_deny_origins_entry_that_is_not_an_origin_is_refused(entry):
    env = {"RELAY_GAME": "g:1", "RELAY_DENY_ORIGINS": f"https://ok.example,{entry}"}
    with pytest.raises(ValueError, match="^RELAY_DENY_ORIGINS"):
        config.load(env)


def test_deny_origins_accepts_ports_ipv6_and_null():
    entries = (
        "http://evil.example:8080,https://[::1]:8443,https://xn--bcher-kva.example,null,"
        "http://[::ffff:7f00:1],http://127.0.0.1,http://example.com.,chrome-extension://abcdef"
    )
    s = config.load({"RELAY_GAME": "g:1", "RELAY_DENY_ORIGINS": entries})
    assert s.deny_origins == frozenset(entries.split(","))


def test_deny_origins_are_trimmed_and_lowercased():
    s = config.load(
        {"RELAY_GAME": "g:1", "RELAY_DENY_ORIGINS": " https://Evil.example , https://bad.example "}
    )
    assert s.deny_origins == frozenset({"https://evil.example", "https://bad.example"})


def test_compression_is_a_flag():
    assert config.load({"RELAY_GAME": "g:1", "RELAY_COMPRESSION": "1"}).compression is True
    with pytest.raises(ValueError, match="RELAY_COMPRESSION"):
        config.load({"RELAY_GAME": "g:1", "RELAY_COMPRESSION": "on"})


def test_unknown_relay_key_is_a_warning():
    s = config.load({"RELAY_GAME": "g:1", "RELAY_MAX_CONECTIONS": "5", "HOME": "/root"})
    assert s.unknown_keys == ("RELAY_MAX_CONECTIONS",)
    assert sum("RELAY_MAX_CONECTIONS" in w for w in config.warnings(s)) == 1
