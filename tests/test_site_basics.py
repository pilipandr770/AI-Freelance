from app.orders import a11y
from tests.test_orders import setting


def test_robots_sitemap_security_txt(client):
    r = client.get("/robots.txt")
    assert "Disallow: /auftrag/" in r.text and "Sitemap: https://felix.example/sitemap.xml" in r.text
    s = client.get("/sitemap.xml")
    assert s.headers["content-type"].startswith("application/xml") and "/barrierefreiheit</loc>" in s.text
    assert "service=dokumente" in s.text and "&" not in s.text.replace("&amp;", "")
    t = client.get("/.well-known/security.txt").text
    assert t.startswith("Contact: mailto:") and "Expires: " in t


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


def test_llms_txt(client):
    r = client.get("/llms.txt")
    assert r.status_code == 200 and r.text.startswith("# Felix")
    from app.orders.catalog import SERVICES
    for key, s in SERVICES.items():
        assert s["title"] in r.text and f"service={key}" in r.text
    assert "inkl. USt." in r.text and "/admin" not in r.text
