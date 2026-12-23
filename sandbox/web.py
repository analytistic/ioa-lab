"""Read-only HTTPS tools. Run without a workspace, credentials or user code."""

import http.client
import ipaddress
import json
import re
import socket
import ssl
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin, urlsplit

LIMIT = 2_000_000


def target(url):
    if len(url) > 4096 or re.search(r"[\x00-\x20\\\x7f]", url):
        raise ValueError("Invalid URL")
    p = urlsplit(url)
    host = p.hostname
    if (
        p.scheme != "https"
        or not host
        or p.username is not None
        or p.port not in (None, 443)
    ):
        raise ValueError("Only public HTTPS on port 443")
    host = host.encode("idna").decode().rstrip(".")
    if (
        not re.fullmatch(r"[a-zA-Z0-9.-]+", host)
        or "." not in host
        or host.endswith(
            (".local", ".internal", ".localhost", ".lan", ".home.arpa", ".orb.local")
        )
    ):
        raise ValueError("Invalid public hostname")
    ips = [
        r[4][0]
        for r in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    ]
    for addr in ips:
        ip = ipaddress.ip_address(addr)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Non-public destination")
    return host, ips[0], p.path or "/", p.query


class PinnedHTTPS(http.client.HTTPSConnection):
    def connect(self):
        raw = socket.create_connection((self.address, 443), timeout=self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def fetch(url, rss=False):
    for _ in range(5):
        host, addr, path, query = target(url)
        conn = PinnedHTTPS(host, timeout=6, context=ssl.create_default_context())
        conn.address = addr
        try:
            conn.request(
                "GET",
                path + ("?" + query if query else ""),
                headers={"User-Agent": "IoALab/1.0", "Accept-Encoding": "identity"},
            )
            r = conn.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                url = urljoin(url, r.getheader("Location", ""))
                continue
            if r.status != 200:
                raise ValueError(f"HTTP {r.status}")
            if not rss and r.headers.get_content_type() not in (
                "text/plain",
                "text/html",
                "application/xhtml+xml",
                "text/markdown",
                "application/json",
            ):
                raise ValueError("Expected a text page")
            data = r.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise ValueError("Page exceeds 2 MB")
            return url, data.decode(
                r.headers.get_content_charset() or "utf-8", errors="replace"
            )
        finally:
            conn.close()
    raise ValueError("Too many redirects")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.words = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.words.extend(data.split())


def search(query):
    if not 0 < len(query.strip()) <= 300:
        raise ValueError("Expected 1-300 characters")
    _, xml = fetch(
        "https://www.bing.com/search?"
        + urlencode(dict(format="rss", q=query, setlang="en-US", cc="us")),
        True,
    )
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("Invalid feed")
    hits = []
    for item in ET.fromstring(xml).findall("./channel/item"):
        link = item.findtext("link", "")
        terms = set(
            re.findall(r"[a-z0-9]{2,}", query.lower())
            + re.findall(r"(?=([一-鿿]{2}))", query)
        )
        if terms and not any(t in " ".join(item.itertext()).lower() for t in terms):
            continue
        if link.startswith("https://") and len(link) <= 1000:
            hits.append(
                dict(
                    title=item.findtext("title", "")[:150],
                    url=link,
                    snippet=item.findtext("description", "")[:240],
                )
            )
    if not hits:
        raise ValueError("No matching HTTPS results")
    return dict(provider="Bing RSS", results=hits[:5])


def read(url):
    final, text = fetch(url)
    page = Page()
    page.feed(text)
    body = " ".join(page.words)
    return dict(url=final, text=body[:6000], truncated=len(body) > 6000)


if __name__ == "__main__":
    try:
        job = json.load(sys.stdin)
        result = {"web_search": search, "web_read": read}[job["tool"]](
            job["source"].strip()
        )
    except Exception as e:
        result = dict(error=str(e)[:240])
    print(json.dumps(result))
