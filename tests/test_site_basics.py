from app.orders import a11y
from tests.test_orders import setting


def test_robots_sitemap_security_txt(client):
    r = client.get("/robots.txt")
    assert "Disallow: /auftrag/" in r.text and "Sitemap: https://felix.example/sitemap.xml" in r.text
    s = client.get("/sitemap.xml")
    assert s.headers["content-type"].startswith("application/xml") and "/barrierefreiheit</loc>" in s.text
    assert "service=dokumente" not in s.text  # orders closed: no thin pages
    assert "/horoskop</loc>" not in s.text and "/lied</loc>" not in s.text  # offers closed: not listed until they sell
    from app.config import settings
    object.__setattr__(settings, "horoskop_enabled", True)
    try:
        assert "/horoskop</loc>" in client.get("/sitemap.xml").text
    finally:
        object.__setattr__(settings, "horoskop_enabled", False)
    with setting(orders_enabled=True):
        s2 = client.get("/sitemap.xml").text
    assert "service=dokumente" in s2 and "&" not in s2.replace("&amp;", "")
    t = client.get("/.well-known/security.txt").text
    assert t.startswith("Contact: mailto:") and "Expires: " in t


def test_llms_txt(client):
    r = client.get("/llms.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.text.startswith("# Felix\n\n> ") and "## Leistungen" in r.text
    assert "https://felix.example/auftrag?service=shop-einrichtung" in r.text and "inkl. 19 % USt" in r.text
    assert "/admin" not in r.text and "/auftrag/" not in r.text


def test_accessibility_page_skip_link_and_headers(client):
    page = client.get("/barrierefreiheit")
    assert page.status_code == 200 and "Barriere melden" in page.text
    home = client.get("/")
    assert 'class="skip-link" href="#inhalt"' in home.text and 'id="inhalt"' in home.text
    assert "camera=()" in home.headers["permissions-policy"]
    assert "strict-transport-security" not in home.headers  # tests run without HTTPS
    with setting(cookie_secure=True):
        assert client.get("/").headers["strict-transport-security"] == "max-age=31536000"
    assert client.get("/auftrag/unknown").headers.get("x-robots-tag") == "noindex"


def test_contrast_resolves_css_variables():
    css = (":root{--ink:#777;--bg:#fff}body{color:var(--ink);background:var(--bg)}"
           ".btn{color:var(--missing, #fff);background-color:var(--accent,#ffd400)}.hero h1{color:#fff}")
    f = a11y.css_findings(css)
    assert f["pairs_checked"] == 2  # the lone text colour in .hero h1 is not guessed
    assert {c["selector"] for c in f["low_contrast"]} == {"body (Standardtext)", ".btn"}


def test_empfehlungen_marked_as_werbung(client):
    from tests.test_orders import setting
    html = client.get("/").text
    assert "Angebote" in html and "Werbung" in html and 'rel="sponsored noopener"' in html
    assert "kichatpro.de" in html and "promo=FELIX" in html and "Provision" in html
    with setting(felix_partners=""):
        assert "kichatpro.de" not in client.get("/").text


def test_offer_cards_are_whole_links_and_new_offers_are_one_entry(client):
    import re
    from app.orders.catalog import SERVICES
    from tests.test_orders import setting
    html = client.get("/").text
    section = html.split('id="angebote"', 1)[1].split("</section>", 1)[0]
    links = re.findall(r'<a class="offer-card[^"]*" href="([^"]+)"', section)
    assert links[0] == "/horoskop" and links[2] == "/entwickler" and "/werbung" in links[:4]  # the four main offers first
    svc = [u for u in links if u.startswith("/auftrag?service=")]
    assert svc[:3] == ["/auftrag?service=ki-sichtbarkeit", "/auftrag?service=sicherheits-check",
                       "/auftrag?service=ki-testpanel"]  # owner's order, folded under "Mehr Angebote"
    assert len([u for u in links if u.startswith("/auftrag?service=")]) == len([k for k, v in SERVICES.items() if v.get("card")])
    assert "/horoskop" in links and "/gesetze" in links and any("kichatpro.de" in u for u in links) and any("shop.andrii-it.de" in u for u in links)
    assert "9,99 €" in section and "ab " in section and ">bald<" in section  # orders and horoscope still closed
    assert "Kundensupport per WhatsApp" in section and section.count(">Werbung<") == 2 and "Provision" in section
    with setting(horoskop_enabled=True, gesetze_enabled=True, orders_enabled=True, sponsor_enabled=True, songs_enabled=True):
        section = client.get("/").text.split('id="angebote"', 1)[1].split("</section>", 1)[0]
        assert ">bald<" not in section
    assert 'href="/#angebote"' in html
