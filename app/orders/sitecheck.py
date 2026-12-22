"""Collects facts about a public website for the KI-Sichtbarkeit check.

Everything fetched here comes from a URL the client typed, so requests are guarded:
http(s) only, public IP addresses only (no internal network), few redirects, size and time limits.
"""
import ipaddress
import socket
import time
import urllib.robotparser
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

USER_AGENT = "FelixKI-Check/1.0 (+https://felix.andrii-it.de)"
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 4
TIMEOUT = 12.0
# Crawlers that decide whether AI assistants and AI search can read a site
AI_BOTS = ["GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User",
           "PerplexityBot", "Google-Extended", "Applebot-Extended", "CCBot", "Meta-ExternalAgent",
           "Googlebot", "Bingbot"]


class UnsafeURL(ValueError):
    pass


def normalize_url(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise UnsafeURL("Bitte eine URL angeben.")
    if "://" not in raw:
        raw = "https://" + raw
    u = urlparse(raw)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise UnsafeURL("Nur http(s)-Adressen sind erlaubt.")
    if u.username or u.password:
        raise UnsafeURL("Adressen mit Zugangsdaten sind nicht erlaubt.")
    if u.port not in (None, 80, 443):
        raise UnsafeURL("Nur Standard-Ports (80/443) sind erlaubt.")
    host = u.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        raise UnsafeURL("Interne Adressen sind nicht erlaubt.")
    try:  # an IP address typed directly is checked right away (names are checked when fetched)
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None and not literal.is_global:
        raise UnsafeURL("Interne Adressen sind nicht erlaubt.")
    return u._replace(fragment="").geturl()


def _resolve_public(host: str) -> None:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise UnsafeURL(f"Domain nicht gefunden: {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise UnsafeURL("Die Adresse zeigt auf ein internes Netz.")


class Fetcher:
    def __init__(self, client: httpx.Client | None = None, resolver=_resolve_public):
        self.client = client or httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        self.resolve = resolver

    def get(self, url: str) -> dict:
        """GET with manual, re-validated redirects. Returns status, final url, headers, text, seconds."""
        start = time.monotonic()
        chain: list[str] = []
        cookies: list[str] = []
        for _ in range(MAX_REDIRECTS + 1):
            url = normalize_url(url)
            self.resolve(urlparse(url).hostname)
            chain.append(url)
            with self.client.stream("GET", url, follow_redirects=False) as r:
                cookies += r.headers.get_list("set-cookie")
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                text = body[:MAX_BYTES].decode(r.encoding or "utf-8", errors="replace")
                return {"status": r.status_code, "url": url, "headers": {k.lower(): v for k, v in r.headers.items()},
                        "text": text, "seconds": round(time.monotonic() - start, 2), "chain": chain, "cookies": cookies}
        raise UnsafeURL("Zu viele Weiterleitungen.")


    def get_bytes(self, url: str, max_bytes: int = 8_000_000) -> dict:
        """Like get(), but returns the raw body (for images). Stops reading at max_bytes and flags `truncated`."""
        for _ in range(MAX_REDIRECTS + 1):
            url = normalize_url(url)
            self.resolve(urlparse(url).hostname)
            with self.client.stream("GET", url, follow_redirects=False) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                body = b""
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        break
                return {"status": r.status_code, "url": url, "content_type": r.headers.get("content-type", ""),
                        "body": body[:max_bytes], "truncated": len(body) > max_bytes}
        raise UnsafeURL("Zu viele Weiterleitungen.")


class _PageParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.meta: dict[str, str] = {}
        self.links: dict[str, str] = {}
        self.lang = ""
        self.headings: list[tuple[str, str]] = []
        self.jsonld: list[str] = []
        self.images = 0
        self.images_no_alt = 0
        self.text: list[str] = []
        self._stack: list[str] = []
        self._buf = ""

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key:
                self.meta[key] = a.get("content", "")[:500]
        elif tag == "link" and a.get("rel"):
            self.links[a["rel"].lower()] = a.get("href", "")
        elif tag == "img":
            self.images += 1
            if not a.get("alt", "").strip():
                self.images_no_alt += 1
        if tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._stack.append("jsonld")
            self._buf = ""
            return
        self._stack.append(tag)
        if tag in ("title", "h1", "h2", "h3"):
            self._buf = ""

    def handle_endtag(self, tag):
        top = self._stack.pop() if self._stack else ""
        while self._stack and top != tag and not (top == "jsonld" and tag == "script"):
            top = self._stack.pop()
        if top == "jsonld":
            self.jsonld.append(self._buf[:5000])
        elif tag == "title" and not self.title:
            self.title = " ".join(self._buf.split())
        elif tag in ("h1", "h2", "h3"):
            self.headings.append((tag, " ".join(self._buf.split())[:200]))

    def handle_data(self, data):
        cur = self._stack[-1] if self._stack else ""
        if cur == "jsonld" or any(t in ("title", "h1", "h2", "h3") for t in self._stack):
            self._buf += data
        if not any(t in self.SKIP or t == "jsonld" for t in self._stack):
            if data.strip():
                self.text.append(data.strip())


def _schema_types(blobs: list[str]) -> list[str]:
    import json
    types: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            t = node.get("@type")
            if isinstance(t, str):
                types.append(t)
            elif isinstance(t, list):
                types.extend(str(x) for x in t)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    for b in blobs:
        try:
            walk(json.loads(b))
        except ValueError:
            types.append("(ungültiges JSON-LD)")
    return sorted(set(types))


def page_facts(html: str) -> dict:
    p = _PageParser()
    try:
        p.feed(html)
    except Exception:  # broken HTML: keep what was parsed
        pass
    text = " ".join(p.text)
    return {
        "title": p.title, "title_length": len(p.title),
        "meta_description": p.meta.get("description", ""), "meta_description_length": len(p.meta.get("description", "")),
        "meta_robots": p.meta.get("robots", ""), "viewport": bool(p.meta.get("viewport")),
        "open_graph": sorted(k for k in p.meta if k.startswith("og:")),
        "canonical": p.links.get("canonical", ""), "lang": p.lang,
        "h1": [h for t, h in p.headings if t == "h1"], "h2": [h for t, h in p.headings if t == "h2"][:25],
        "structured_data_types": _schema_types(p.jsonld),
        "images": p.images, "images_without_alt": p.images_no_alt,
        "word_count": len(text.split()), "text_excerpt": text[:6000],
    }


def robots_facts(robots_txt: str | None, page_url: str) -> dict:
    if robots_txt is None:
        return {"present": False, "bots": {b: True for b in AI_BOTS}, "sitemaps": []}
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(robots_txt.splitlines())
    return {"present": True, "bots": {b: rp.can_fetch(b, page_url) for b in AI_BOTS},
            "sitemaps": rp.site_maps() or [], "excerpt": robots_txt[:3000]}


def collect(url: str, fetcher: Fetcher | None = None) -> dict:
    """All facts the report is based on. Raises UnsafeURL for forbidden targets."""
    f = fetcher or Fetcher()
    page = f.get(url)
    origin = "{0.scheme}://{0.netloc}".format(urlparse(page["url"]))
    facts = {"requested_url": url, "final_url": page["url"], "http_status": page["status"],
             "https": page["url"].startswith("https://"), "load_seconds": page["seconds"],
             "x_robots_tag": page["headers"].get("x-robots-tag", ""), "page": page_facts(page["text"])}

    def optional(path: str) -> dict | None:
        try:
            r = f.get(origin + path)
        except (httpx.HTTPError, UnsafeURL):
            return None
        return r if r["status"] == 200 else None

    robots = optional("/robots.txt")
    facts["robots_txt"] = robots_facts(robots["text"] if robots else None, page["url"])
    llms = optional("/llms.txt")
    facts["llms_txt"] = {"present": bool(llms and "<html" not in llms["text"][:500].lower()),
                         "excerpt": llms["text"][:1500] if llms else ""}
    sitemap_url = (facts["robots_txt"]["sitemaps"] or [origin + "/sitemap.xml"])[0]
    sm = optional(urlparse(sitemap_url).path or "/sitemap.xml") if sitemap_url.startswith(origin) else None
    facts["sitemap"] = {"url": sitemap_url, "reachable": bool(sm), "url_count": sm["text"].count("<loc>") if sm else 0}
    return facts
