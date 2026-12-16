import json

import pytest

from app.config import settings
from app.orders import a11y
from app.orders.seccheck import FAIL, INFO, PASS, WARN
from tests.test_orders import csrf, last_order

BAD = """<!DOCTYPE html><html><head><title></title>
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<link rel="stylesheet" href="/s.css"><link rel="stylesheet" href="https://cdn.example/x.css">
<style>.muted{color:#999;background-color:#fff} a:focus{outline:none}</style></head>
<body><div><img src="/logo.png"><a href="/x"><i class="icon"></i></a><a href="/more">mehr</a>
<h1>Shop</h1><h3>Angebote</h3><form><input name="email" placeholder="E-Mail"><button class="go"></button>
<input type="submit" value="Senden"></form><div tabindex="3">x</div><iframe src="https://maps.example"></iframe>
<video autoplay src="v.mp4"></video><p id="a">1</p><p id="a">2</p>
<table><tr><td>a</td></tr><tr><td>b</td></tr></table></div></body></html>"""

GOOD = """<!DOCTYPE html><html lang="de"><head><title>Bäckerei Muster</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><style>body{color:#222;background:#fff}
a:focus{outline:none;box-shadow:0 0 0 3px #00f}</style></head>
<body><a href="#inhalt">Zum Inhalt springen</a><header><nav><a href="/"><img src="/l.png" alt="Bäckerei Muster"></a>
<a href="/barrierefreiheit">Barrierefreiheit</a></nav></header><main id="inhalt"><h1>Brot</h1><h2>Sortiment</h2>
<img src="/deko.png" alt=""><form><label for="m">E-Mail</label><input id="m" name="m">
<label>Name <input name="n"></label><button aria-label="Suchen"><svg></svg></button></form>
<table><tr><th>Brot</th></tr><tr><td>Roggen</td></tr></table></main><footer></footer></body></html>"""


def status(checks):
    return {c["id"]: c["status"] for c in checks}


def test_bad_page_findings():
    checks, facts = a11y.page_checks(BAD, css="")
    s = status(checks)
    for cid in ("lang", "title", "zoom", "alt", "labels", "link_names", "button_names", "contrast"):
        assert s[cid] == FAIL, cid
    for cid in ("vague_links", "headings", "skip_link", "landmarks", "iframe_title", "tabindex", "autoplay", "dup_ids",
                "tables", "statement", "focus"):
        assert s[cid] == WARN, cid
    contrast = next(c for c in checks if c["id"] == "contrast")
    assert "2,85:1" in contrast["detail"]


def test_good_page_passes():
    checks, _ = a11y.page_checks(GOOD)
    assert all(c["status"] in (PASS, INFO) for c in checks), [c for c in checks if c["status"] not in (PASS, INFO)]


def test_contrast_math_and_colors():
    assert a11y.contrast((0, 0, 0), (255, 255, 255)) == 21.0
    assert a11y.parse_color("#FFF") == (255, 255, 255)
    assert a11y.parse_color("rgb(10, 20, 30)") == (10, 20, 30)
    assert a11y.parse_color("rgba(0,0,0,.5)") is None  # transparency is not judged
    assert a11y.css_findings("@media (min-width:1px){.x{color:#777;background:#fff}}")["low_contrast"]


def test_collect_same_site_only():
    seen = []

    class F:
        def get(self, url):
            seen.append(url)
            if url.endswith(".css"):
                return {"status": 200, "url": url, "text": ".btn{color:#fff;background:#ff0}"}
            return {"status": 200, "url": url, "text": BAD}
    facts = a11y.collect("https://shop.example", "https://shop.example/kontakt\nhttps://evil.example/x\n/warenkorb\n/agb",
                         fetcher=F())
    assert [p["url"] for p in facts["pages"]] == ["https://shop.example", "https://shop.example/kontakt",
                                                   "https://shop.example/warenkorb"]
    assert "https://cdn.example/x.css" not in seen and seen.count("https://shop.example/s.css") == 1  # cached, own host only
    assert facts["grade"] in "DEF" and facts["stylesheets_checked"] == 1
    assert any(".btn" in c["detail"] for c in facts["pages"][0]["checks"] if c["id"] == "contrast")


def test_run_passes_facts_to_report(monkeypatch):
    class F:
        def get(self, url):
            return {"status": 200, "url": url, "text": GOOD}
    captured = {}

    def fake(system, prompt, settings_, **kw):
        captured["prompt"] = prompt
        return "# Bericht", {"models": ["claude-opus-5-5"], "api_cost_eur": 0.1}
    monkeypatch.setattr(a11y, "write_report", fake)
    report, usage = a11y.run({"url": "https://b.example"}, settings, fetcher=F())
    assert usage["grade"] == "A" and usage["pages"] == 1 and "<pruefdaten>" in captured["prompt"]


def test_order_form(logged_in):
    path = "/auftrag?service=barrierefreiheit"
    assert "weitere Seiten" in logged_in.get(path).text
    r = logged_in.post("/auftrag", data={"service": "barrierefreiheit", "url": "shop.example",
                                         "weitere_seiten": "/kontakt\nhttps://other.example/x", "name": "E", "email": "e@b.de",
                                         "consent_agb": "1", "consent_datenschutz": "1", "consent_ki": "1",
                                         "consent_unternehmer": "1", "csrf": csrf(logged_in, path)})
    assert r.status_code == 303
    inputs = json.loads(last_order().inputs_json)
    assert inputs["weitere_seiten"] == "https://shop.example/kontakt"
