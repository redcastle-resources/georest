"""georest.mcp._network: what a hosted server may connect to.

The checks are audit hooks, which cannot be removed once added, so every
test that turns them on runs in a fresh Python process. Each one stands up
a web server on 127.0.0.1 and lets the checks treat that one address as
public, the way a real catalog's address is; what it redirects or links to
is then the thing tested.
"""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

try:
    from georest.mcp import _network, server
except ImportError:  # the optional "mcp" extra is not installed
    _network = server = None

# A web server on 127.0.0.1 that answers each path from ROUTES with
# (status, headers, body); the script after it runs with the checks on.
_SERVE = textwrap.dedent('''
    import http.server, json, sys, threading
    from georest.mcp import _network

    ROUTES = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = ROUTES.get(self.path.split("?")[0], (404, {}, b""))
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    BASE = "http://127.0.0.1:%d" % httpd.server_address[1]
    _network.install(allow=["127.0.0.1"])
''')


def _run(script: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", _SERVE + textwrap.dedent(script)],
                          capture_output=True, text=True, timeout=120)


@unittest.skipIf(_network is None, 'needs the "mcp" extra')
class Refusals(unittest.TestCase):
    """The rule itself, without turning it on in this process."""

    def test_only_web_addresses_are_opened(self):
        for url in ("file:///etc/passwd", "FILE:///C:/x", "ftp://example.com/x", "data:,secret"):
            self.assertIsNotNone(_network.refusal("urllib.Request", (url, None, {}, "GET")), url)
        for url in ("https://example.com/", "http://example.com/"):
            self.assertIsNone(_network.refusal("urllib.Request", (url, None, {}, "GET")), url)

    def test_internal_addresses_are_refused(self):
        for host in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.169.254",
                     "100.64.0.1", "0.0.0.0", "::1", "fe80::1", "::ffff:127.0.0.1", "fd00::1",
                     "localhost"):
            self.assertIsNotNone(_network.refusal("socket.connect", (None, (host, 443))), host)

    def test_public_addresses_pass(self):
        for host in ("8.8.8.8", "2001:4860:4860::8888"):
            self.assertIsNone(_network.refusal("socket.connect", (None, (host, 443))), host)

    def test_a_unix_socket_is_not_a_network_address(self):
        self.assertIsNone(_network.refusal("socket.connect", (None, "/tmp/sock")))

    def test_the_tools_own_url_check_uses_the_same_rule(self):
        with mock.patch.object(server.socket, "getaddrinfo",
                               return_value=[(2, 1, 6, "", ("100.64.0.1", 443))]):
            with self.assertRaises(ValueError):
                server.public_https_url("https://shared.example/")


@unittest.skipIf(_network is None, 'needs the "mcp" extra')
class HostedServer(unittest.TestCase):

    def test_main_turns_the_checks_on_unless_local(self):
        local = server.LOCAL
        try:
            with mock.patch.object(server.mcp, "run"), mock.patch.object(_network, "install") as on:
                server.main([])
                self.assertEqual(on.call_count, 1)
                server.main(["--local"])
                self.assertEqual(on.call_count, 1)
        finally:
            server.LOCAL = local

    def test_a_redirect_to_an_internal_address_is_refused(self):
        done = _run('''
            ROUTES["/go"] = (302, {"Location": "http://127.0.0.2:9/latest/meta-data/"}, b"")
            from georest.esri import _http as esri
            from georest.cloud import _http as cloud
            for name, fetch in (("esri", lambda: esri.fetch_json(BASE + "/go")),
                                ("cloud", lambda: cloud.fetch_json(BASE + "/go"))):
                try:
                    fetch()
                    print(name, "FETCHED")
                except Exception as exc:
                    print(name, "refused" if "public addresses only" in repr(exc) else repr(exc))
        ''')
        self.assertEqual(done.stdout.split(), ["esri", "refused", "cloud", "refused"], done.stderr)

    def test_a_stac_next_link_cannot_read_a_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret = os.path.join(tmp, "secret.json")
            with open(secret, "w") as f:
                f.write("LOCAL-FILE-CONTENTS: a key, a password")  # not JSON: the error quotes it
            href = "file:///" + secret.replace("\\", "/").lstrip("/")
            done = _run(f'''
                page = {{"collections": [{{"id": "a"}}], "links": [{{"rel": "next", "href": {href!r}}}]}}
                ROUTES["/collections"] = (200, {{"Content-Type": "application/json"}},
                                          json.dumps(page).encode())
                from georest.cloud import stac
                try:
                    print(stac._all_collections(BASE, 100))
                except Exception as exc:
                    print(repr(exc))
            ''')
        self.assertNotIn("LOCAL-FILE-CONTENTS", done.stdout + done.stderr)
        self.assertIn("web addresses only", done.stdout, done.stderr)

    def test_an_allowed_fetch_and_the_servers_own_event_loop_still_work(self):
        done = _run('''
            ROUTES["/ok"] = (200, {"Content-Type": "application/json"}, b'{"ok": true}')
            from georest.cloud import _http as cloud
            print(cloud.fetch_json(BASE + "/ok"))
            import asyncio
            from georest.mcp import server
            out = asyncio.run(server.mcp.call_tool("describe_fia_grouping", {"label": "forest type"}))
            print("loop ok")
        ''')
        self.assertIn("{'ok': True}", done.stdout, done.stderr)
        self.assertIn("loop ok", done.stdout, done.stderr)


if __name__ == "__main__":
    unittest.main()
