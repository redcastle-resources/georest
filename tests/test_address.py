"""georest._address.public_ip, the one rule for "is this a public address",
and the places that use it without the MCP server: a static catalog's links,
a file read by URL, a STAC catalog's next-page link."""

import unittest
from unittest import mock

from georest._address import public_ip
from georest.agentkit import inspect as agentkit_inspect
from georest.cloud import _static, stac


class PublicIp(unittest.TestCase):

    def test_internal_addresses(self):
        for a in ("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.169.254",
                  "100.64.0.1", "0.0.0.0", "240.0.0.1", "224.0.0.1", "::1", "::", "fe80::1%eth0",
                  "fd00::1", "ff02::1", "2001:db8::1"):
            self.assertFalse(public_ip(a), a)

    def test_ipv6_with_an_internal_ipv4_inside(self):
        for a in ("::ffff:127.0.0.1", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "2002:7f00:1::",
                  "2002:a00:1::", "::7f00:1", "::a00:1"):
            self.assertFalse(public_ip(a), a)

    def test_tunnels_refused_outright(self):
        self.assertFalse(public_ip("64:ff9b:1::808:808"))  # local-use NAT64
        self.assertFalse(public_ip("2001:0:4136:e378:8000:63bf:3fff:fdd2"))  # Teredo

    def test_public_addresses(self):
        for a in ("8.8.8.8", "2001:4860:4860::8888", "2606:4700::1111",
                  "::ffff:8.8.8.8", "64:ff9b::808:808", "2002:808:808::"):
            self.assertTrue(public_ip(a), a)

    def test_bytes_and_address_objects(self):
        import ipaddress
        self.assertFalse(public_ip(b"127.0.0.1"))
        self.assertTrue(public_ip(ipaddress.ip_address("8.8.8.8")))

    def test_not_an_address(self):
        for a in ("example.com", "", b"\xff", "127.0.0.1:80"):
            with self.assertRaises(ValueError):
                public_ip(a)


class SameRuleElsewhere(unittest.TestCase):

    def test_a_static_catalogs_links(self):
        for url in ("http://100.64.0.1/c.json", "https://[64:ff9b::7f00:1]/c.json",
                    "https://[::ffff:10.0.0.1]/c.json"):
            self.assertIsNotNone(_static.not_public(url), url)
        self.assertIsNone(_static.not_public("https://8.8.8.8/c.json"))
        self.assertIsNone(_static.not_public("https://catalog.example/c.json"))  # names are not resolved

    def test_a_file_read_by_url(self):
        with mock.patch.object(agentkit_inspect.socket, "getaddrinfo",
                               return_value=[(23, 1, 6, "", ("64:ff9b::7f00:1", 443, 0, 0))]):
            with self.assertRaises(ValueError):
                agentkit_inspect._public_https("https://nat64.example/x.tif")


class StacNextLink(unittest.TestCase):
    """Without the hosted server's checks (the library, or --local), a web
    catalog's next link still may not lead to a local file."""

    def test_a_web_catalogs_next_link_must_stay_on_the_web(self):
        page = {"links": [{"rel": "next", "href": "file:///etc/passwd"}]}
        with self.assertRaises(ValueError):
            stac._next_url(page, "https://catalog.example/collections")
        with self.assertRaises(ValueError):
            stac._next_request(page, "https://catalog.example/search", {})

    def test_ordinary_next_links_still_work(self):
        self.assertEqual(stac._next_url({"links": [{"rel": "next", "href": "?page=2"}]},
                                        "https://catalog.example/collections"),
                         "https://catalog.example/collections?page=2")
        self.assertEqual(stac._next_url({"links": [{"rel": "next", "href": "page2.json"}]},
                                        "file:///data/page1.json"),
                         "file:///data/page2.json")  # a catalog on disk pages on disk


if __name__ == "__main__":
    unittest.main()
