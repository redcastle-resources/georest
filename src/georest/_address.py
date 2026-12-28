"""Whether an IP address is a public one: the one rule georest uses wherever
it decides that (what a hosted MCP server connects to, its tools' URLs, the
links a static catalog leads to, a file read by URL).

Python's ``is_global`` alone is not enough, and it differs between Python
versions. Some IPv6 forms carry an IPv4 address inside them and reach that
address: NAT64 (``64:ff9b::7f00:1`` is 127.0.0.1), 6to4 (``2002:7f00:1::``)
and the old IPv4-compatible form (``::7f00:1``). Python 3.12 counts all three
as global, so a loopback address written that way passed. They are judged
here by the IPv4 address inside. Local-use NAT64 (``64:ff9b:1::/48``) and
Teredo tunnels are refused outright.

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import ipaddress

_NAT64 = ipaddress.ip_network("64:ff9b::/96")           # RFC 6052, well-known prefix
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")   # RFC 8215, local use
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")        # deprecated (RFC 4291)


def public_ip(address) -> bool:
    """Whether ``address`` is a public (global) IP address.

    ``address`` is text, bytes or an :mod:`ipaddress` object; a zone
    (``%eth0``) is ignored. An IPv6 address with an IPv4 address inside it
    (mapped, NAT64, 6to4, IPv4-compatible) is judged by that IPv4 address.
    Raises ValueError if ``address`` is not an IP address.
    """
    if isinstance(address, (bytes, bytearray)):
        address = bytes(address).decode("ascii")  # UnicodeDecodeError is a ValueError
    ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    if ip.version == 6:
        if ip in _NAT64_LOCAL or ip.teredo:
            return False
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and (ip in _NAT64 or ip in _IPV4_COMPATIBLE):
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            ip = inner
    return ip.is_global and not ip.is_multicast and not ip.is_reserved
