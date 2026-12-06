"""The hand-off: one PROXY protocol v1 line written to the game before any client bytes.

Only the family and the client address carry information. PROXY v1 also
requires a destination address of the same family and two ports, which the
relay fills with the loopback address of that family, source port 0 and the
game port.
"""

from __future__ import annotations

import ipaddress


def proxy_v1(address: ipaddress.IPv4Address | ipaddress.IPv6Address, game_port: int) -> bytes:
    if address.version == 4:
        family, destination = "TCP4", "127.0.0.1"
    else:
        family, destination = "TCP6", "::1"
    return f"PROXY {family} {address} {destination} 0 {game_port}\r\n".encode("ascii")
