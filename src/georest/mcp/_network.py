"""What a hosted georest server may connect to.

georest as a library reaches whatever its caller asks. Its MCP server takes
addresses from a chat, so unless it was started ``--local`` it calls
:func:`install` once at start. From then on two checks run in the server's
process, as Python audit hooks (which cannot be removed once added):

- **Web addresses only.** Every request urllib opens, a redirect included,
  must be ``http`` or ``https``. urllib would otherwise open ``file:``,
  ``ftp:`` and ``data:`` addresses, so a STAC catalog whose ``next`` link
  named ``file:///...`` had a local file read into the error message. Plain
  ``http`` is allowed because catalogs link onward with it; the address
  check below still applies to it.
- **Public addresses only.** Every connection Python's socket module makes
  is checked as it is made: after DNS and after any redirect, so neither a
  name that resolves to an internal address nor a 30x to one gets past it.
  Loopback, private networks, link-local (where cloud metadata lives), the
  shared 100.64/10 range, every other non-global address, and IPv6 forms
  that carry one of those inside them (see :mod:`georest._address`) are
  refused, however they were reached: a tool's own URL, a redirect, a STAC
  ``next`` link or a static catalog's child.

A configured proxy is allowed at its own address and port only. Through a
proxy the server connects to the proxy, not the target, so when a proxy is
set each request's target is checked too, by the addresses this machine's
DNS gives for it. A name this machine cannot resolve is left to the proxy.

Not covered: connections made outside Python's socket module. GDAL and
rasterio read ``/vsicurl/`` addresses through libcurl, which these hooks do
not see; the tools check such URLs before handing them over
(:func:`georest.mcp.server.public_https_url`), but a redirect libcurl
follows is not checked.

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

from .._address import public_ip

#: what urllib may open once the checks are on
SCHEMES = ("http", "https")

_installed = False
#: (address, port) of each configured proxy: the only non-public places a
#: connection may reach
_proxies: set = set()
#: the URL schemes a proxy is set for, whose targets are checked per request
_proxied_schemes: set = set()
#: addresses to treat as public at any port (tests only)
_allowed: set = set()
#: Windows has no native socketpair: Python makes one by connecting to its
#: own listener on 127.0.0.1, and every asyncio loop (the MCP server's) starts
#: with one. That connect is allowed, and only that one.
_socketpair_code = None


class Refused(PermissionError):
    """A connection or request these checks will not allow."""


def _canonical(address: str) -> str:
    """``address`` written one way (no zone, IPv6 compressed), so two
    spellings of one address compare equal; unchanged if it is not one."""
    try:
        return str(ipaddress.ip_address(address.split("%", 1)[0]))
    except ValueError:
        return address


def _addresses(host: str, port) -> list:
    """The IP addresses ``host`` stands for: itself if it is one."""
    try:
        return [str(ipaddress.ip_address(host.split("%", 1)[0]))]
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, port or 0, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []  # resolves to nothing, so the connect fails on its own
    return [_canonical(info[4][0]) for info in infos]


def _not_public(host: str, port) -> str | None:
    """Why connecting to ``host`` is refused, or None."""
    for ip in _addresses(host, port):
        if ip in _allowed or (ip, port) in _proxies:
            continue
        try:
            if public_ip(ip):
                continue
        except ValueError:
            pass
        return (f"georest's hosted server connects to public addresses only; {host} is not one "
                "(loopback, private, link-local and shared addresses are refused)")
    return None


def refusal(event: str, args) -> str | None:
    """Why the audited ``event`` must be refused, or None."""
    if event == "urllib.Request":
        parts = urllib.parse.urlsplit(str(args[0]))
        scheme = parts.scheme.lower()
        if scheme not in SCHEMES:
            return f"georest's hosted server opens web addresses only (http, https), not {scheme}:"
        if scheme in _proxied_schemes and parts.hostname:
            try:
                port = parts.port or (443 if scheme == "https" else 80)
            except ValueError:
                return None  # a malformed port: urllib refuses it itself
            return _not_public(parts.hostname, port)
        return None
    if event != "socket.connect":
        return None
    address = args[1] if len(args) > 1 else None
    if not (isinstance(address, tuple) and address):
        return None  # a Unix socket: not a network address
    host = address[0]
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    if not isinstance(host, str):
        return None
    return _not_public(host, address[1] if len(address) > 1 else 0)


def _hook(event, args):
    if event not in ("socket.connect", "urllib.Request"):
        return
    if (event == "socket.connect" and _socketpair_code is not None
            and sys._getframe(1).f_code is _socketpair_code):
        return
    why = refusal(event, args)
    if why:
        raise Refused(why)


def install(allow=()) -> None:
    """Turn the checks on for the rest of this process. ``allow``: addresses
    to treat as public at any port (for tests). Calling it again changes
    nothing."""
    global _installed, _socketpair_code
    if _installed:
        return
    for scheme, proxy in urllib.request.getproxies().items():
        if scheme == "no" or not proxy:
            continue
        parts = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            continue
        if parts.hostname:
            _proxies.update((ip, port) for ip in _addresses(parts.hostname, port))
            _proxied_schemes.add(scheme.lower())
    _allowed.update(_canonical(str(a)) for a in allow)
    if sys.platform == "win32":
        _socketpair_code = getattr(socket.socketpair, "__code__", None)
    sys.addaudithook(_hook)
    _installed = True
