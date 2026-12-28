"""What a hosted georest server may connect to.

georest as a library reaches whatever its caller asks. Its MCP server takes
addresses from a chat, so unless it was started ``--local`` it calls
:func:`install` once at start. From then on two checks run in the server's
process, as Python audit hooks (which cannot be removed once added):

- **Web addresses only.** Every request urllib opens, a redirect included,
  must be ``http`` or ``https``. urllib would otherwise open ``file:``,
  ``ftp:`` and ``data:`` addresses, so a STAC catalog whose ``next`` link
  named ``file:///...`` had a local file read into the error message.
- **Public addresses only.** Every connection is checked as it is made:
  after DNS and after any redirect, so neither a name that resolves to an
  internal address nor a 30x to one gets past it. Loopback, private
  networks, link-local (where cloud metadata lives), the shared 100.64/10
  range and every other non-global address are refused, however they were
  reached: a tool's own URL, a redirect, a STAC ``next`` link or a static
  catalog's child.

A configured proxy's own addresses are allowed. Through a proxy it is the
proxy that reaches the target, so what lies behind it is checked only by
the tools' own URL check (:func:`georest.mcp.server.public_https_url`).

geeViz's sandbox checks georest the same way, at the connect, when a chat's
code calls it there (``_connect_refusal`` in geeViz/mcp/server.py).

Copyright 2026 Ryan Rock and Ian Housman

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
"""
from __future__ import annotations

import ipaddress
import socket
import sys
import urllib.parse
import urllib.request

#: what urllib may open once the checks are on
SCHEMES = ("http", "https")

_installed = False
#: addresses a connection may reach although they are not public: the proxy's
_allowed: set = set()
#: Windows has no native socketpair: Python makes one by connecting to its
#: own listener on 127.0.0.1, and every asyncio loop (the MCP server's) starts
#: with one. That connect is allowed, and only that one.
_socketpair_code = None


def public_ip(address) -> bool:
    """Whether ``address`` is a public (global) IP address. An IPv4 address
    written as IPv6 (``::ffff:127.0.0.1``) is judged as the IPv4 address."""
    ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _addresses(host: str, port) -> list:
    """The IP addresses ``host`` stands for: itself if it is one."""
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return [host]
    except ValueError:
        pass
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, port or 0, proto=socket.IPPROTO_TCP)]
    except (OSError, UnicodeError):
        return []  # resolves to nothing, so the connect fails on its own


def refusal(event: str, args) -> str | None:
    """Why the audited ``event`` must be refused, or None."""
    if event == "urllib.Request":
        scheme = urllib.parse.urlsplit(str(args[0])).scheme.lower()
        if scheme not in SCHEMES:
            return f"georest's hosted server opens web addresses only (http, https), not {scheme}:"
        return None
    if event != "socket.connect":
        return None
    address = args[1] if len(args) > 1 else None
    if not (isinstance(address, tuple) and address and isinstance(address[0], str)):
        return None  # a Unix socket: not a network address
    host = address[0]
    for ip in _addresses(host, address[1] if len(address) > 1 else 0):
        if ip in _allowed:
            continue
        try:
            if public_ip(ip):
                continue
        except ValueError:
            pass
        return (f"georest's hosted server connects to public addresses only; {host} is not one "
                "(loopback, private, link-local and shared addresses are refused)")
    return None


def _hook(event, args):
    if event not in ("socket.connect", "urllib.Request"):
        return
    if (event == "socket.connect" and _socketpair_code is not None
            and sys._getframe(1).f_code is _socketpair_code):
        return
    why = refusal(event, args)
    if why:
        raise PermissionError(why)


def install(allow=()) -> None:
    """Turn the checks on for the rest of this process. ``allow``: addresses
    to treat as public (for tests). Calling it again changes nothing."""
    global _installed, _socketpair_code
    if _installed:
        return
    for scheme, proxy in urllib.request.getproxies().items():
        if scheme == "no" or not proxy:
            continue
        parts = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
        if parts.hostname:
            _allowed.update(_addresses(parts.hostname, parts.port))
    _allowed.update(str(a) for a in allow)
    if sys.platform == "win32":
        _socketpair_code = getattr(socket.socketpair, "__code__", None)
    sys.addaudithook(_hook)
    _installed = True
