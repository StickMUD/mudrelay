import functools
import ipaddress

import pytest

from mudrelay import address

LOOP = "127.0.0.1"
res = functools.partial(address.resolve, hops=1, allow_insecure=False)


def ip(text):
    return ipaddress.ip_address(text)


def test_forged_element_left_of_the_trusted_hop_is_ignored():
    assert res(LOOP, ["6.6.6.6, 203.0.113.7"], ["https"]).address == ip("203.0.113.7")


def test_forged_separate_line_is_ignored():
    assert res(LOOP, ["6.6.6.6", "203.0.113.7"], ["https"]).address == ip("203.0.113.7")


def test_two_hops():
    c = address.resolve(
        LOOP, ["6.6.6.6, 198.51.100.2, 10.0.0.5"], ["https"], hops=2, allow_insecure=False
    )
    assert c.address == ip("198.51.100.2")


def test_chain_shorter_than_hops_is_refused():
    with pytest.raises(address.Refused):
        address.resolve(LOOP, ["10.0.0.5"], ["https"], hops=2, allow_insecure=False)


def test_spaces_and_empty_elements():
    assert res(LOOP, [" 203.0.113.7 , "], ["https"]).address == ip("203.0.113.7")


def test_missing_header_is_refused():
    with pytest.raises(address.Refused):
        res(LOOP, [], ["https"])


def test_peer_that_is_not_loopback_is_refused():
    with pytest.raises(address.Refused):
        res("192.0.2.9", ["203.0.113.7"], ["https"])


@pytest.mark.parametrize("peer", ["::1", "::ffff:127.0.0.1"])
def test_loopback_peers(peer):
    assert res(peer, ["203.0.113.7"], ["https"]).address == ip("203.0.113.7")


@pytest.mark.parametrize("proto", [["https"], ["HTTPS"], ["wss"], ["http", "https"]])
def test_encrypted(proto):
    assert res(LOOP, ["203.0.113.7"], proto).encrypted is True


@pytest.mark.parametrize("proto", [[], ["http"], ["https, http"], ["https", "http"]])
def test_not_encrypted(proto):
    with pytest.raises(address.NotEncrypted):
        res(LOOP, ["203.0.113.7"], proto)
    c = address.resolve(LOOP, ["203.0.113.7"], proto, hops=1, allow_insecure=True)
    assert c.encrypted is False


def test_direct_mode():
    c = address.resolve("192.0.2.9", ["6.6.6.6"], ["https"], hops=0, allow_insecure=True)
    assert c.address == ip("192.0.2.9")
    assert c.encrypted is False


def test_direct_mode_without_the_switch_is_refused():
    with pytest.raises(address.Refused):
        address.resolve("192.0.2.9", ["6.6.6.6"], ["https"], hops=0, allow_insecure=False)


def test_refusal_reason_is_log_safe():
    with pytest.raises(address.Refused) as exc:
        res(LOOP, ["x" * 5000], ["https"])
    assert len(str(exc.value)) < 300


def test_not_encrypted_is_a_refusal():
    assert issubclass(address.NotEncrypted, address.Refused)


def test_encryption_refusal_reason_is_log_safe():
    with pytest.raises(address.NotEncrypted) as exc:
        res(LOOP, ["203.0.113.7"], ["x" * 5000])
    assert len(str(exc.value)) < 300


def test_missing_forwarded_proto_is_named_as_missing():
    with pytest.raises(address.NotEncrypted, match="no X-Forwarded-Proto"):
        res(LOOP, ["203.0.113.7"], [])


def test_encryption_refusal_shows_the_value_as_sent():
    with pytest.raises(address.NotEncrypted, match="'HTTP'"):
        res(LOOP, ["203.0.113.7"], ["HTTP"])


def test_direct_mode_converts_a_mapped_peer():
    c = address.resolve("::ffff:192.0.2.9", [], [], hops=0, allow_insecure=True)
    assert c.address == ip("192.0.2.9")


def test_direct_mode_drops_the_zone_of_a_link_local_peer():
    c = address.resolve("fe80::1%en0", [], [], hops=0, allow_insecure=True)
    assert c.address == ip("fe80::1")


def test_cap_key_is_the_ipv4_address():
    assert address.cap_key(ip("203.0.113.7")) == "203.0.113.7"


def test_cap_key_groups_ipv6_by_64():
    same = address.cap_key(ip("2001:db8:1:2::1"))
    assert address.cap_key(ip("2001:db8:1:2:ffff::9")) == same
    assert address.cap_key(ip("2001:db8:1:3::1")) != same
