from contextlib import contextmanager
from types import SimpleNamespace

import httpx

from app.config import settings
from app.orders import seccheck, sitecheck
from tests.test_orders import FORM, csrf, last_order, setting


def status(checks, cid):
    return next(c["status"] for c in checks if c["id"] == cid)


GOOD_HEADERS = {
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "content-security-policy": "default-src 'self'; frame-ancestors 'none'",
    "x-content-type-options": "nosniff", "referrer-policy": "strict-origin-when-cross-origin",
    "permissions-policy": "camera=()", "server": "nginx",
}


def test_good_headers_pass():
    checks = seccheck.header_checks(GOOD_HEADERS)
    assert all(c["status"] == "pass" for c in checks), checks


def test_bad_headers():
    checks = seccheck.header_checks({"server": "Apache/2.4.29 (Ubuntu)", "x-powered-by": "PHP/7.2.1",
                                     "strict-transport-security": "max-age=300"})
    assert status(checks, "hsts") == "warn"
    assert status(checks, "csp") == "fail" and status(checks, "framing") == "fail"
    assert status(checks, "version_leak") == "warn"


def test_cookies():
    ok = seccheck.cookie_checks(["sid=1; Secure; HttpOnly; SameSite=Lax"], True)
    bad = seccheck.cookie_checks(["sid=1; Path=/"], True)
    assert ok[0]["status"] == "pass" and bad[0]["status"] == "warn" and "Secure" in bad[0]["detail"]


HTML = """<html><head><meta name="generator" content="WordPress 6.1.1">
<script src="https://cdn.example.net/lib.js"></script>
<script src="https://cdn2.example.net/x.js" integrity="sha384-abc"></script>
<script src="/wp-includes/js/jquery/jquery.min.js?ver=3.6.1"></script>
<img src="http://insecure.example.org/a.png"></head>
<body><form action="http://shop.beispiel.de/login"><input type="password"></form></body></html>"""


def test_html_checks():
    checks, facts = seccheck.html_checks(HTML, "https://www.beispiel.de/")
    assert status(checks, "mixed") == "fail" and status(checks, "forms") == "fail"
    assert status(checks, "sri") == "warn" and "cdn.example.net" in facts["external_script_hosts"]
    assert status(checks, "software") == "warn" and facts["libraries"]["WordPress"] == ["3.6.1"]


def test_dns_checks():
    good = seccheck.dns_checks({"mx": ["10 mx.beispiel.de."], "spf": ["v=spf1 mx -all"],
                                "dmarc": ["v=DMARC1; p=reject"], "caa": []})
    bad = seccheck.dns_checks({"mx": ["10 mx."], "spf": ["v=spf1 +all"], "dmarc": ["v=DMARC1; p=none"], "caa": []})
    assert status(good, "spf") == "pass" and status(good, "dmarc") == "pass"
    assert status(bad, "spf") == "warn" and status(bad, "dmarc") == "warn"


def test_score_and_grade():
    checks = [{"status": "pass", "weight": 3}, {"status": "fail", "weight": 1}, {"status": "info", "weight": 0}]
    assert seccheck.score(checks) == (75, "C")
    assert seccheck.score([{"status": "pass", "weight": 1}]) == (100, "A")


def fake_site():
    requested = []

    def handler(req: httpx.Request):
        requested.append(str(req.url))
        if req.url.scheme == "http":
            return httpx.Response(301, headers={"location": "https://www.beispiel.de/"})
        if req.url.path == "/":
            return httpx.Response(200, text=HTML, headers={**GOOD_HEADERS, "set-cookie": "sid=1; Path=/"})
        if req.url.path == "/.well-known/security.txt":
            return httpx.Response(200, text="Contact: mailto:sec@beispiel.de\nExpires: 2027-12-31T00:00:00Z")
        return httpx.Response(404)
    f = sitecheck.Fetcher(client=httpx.Client(transport=httpx.MockTransport(handler)), resolver=lambda h: None)
    return f, requested


TLS = lambda host: {"ok": True, "version": "TLSv1.3", "expires": "2027-03-01T00:00:00+00:00", "days_left": 76,  # noqa: E731
                    "issuer": "Let's Encrypt"}
DNS = lambda d: {"domain": d, "mx": ["10 mx."], "spf": ["v=spf1 mx -all"], "dmarc": [], "caa": []}  # noqa: E731


def test_collect_is_passive():
    f, requested = fake_site()
    facts = seccheck.collect("beispiel.de", f, TLS, DNS)
    paths = {httpx.URL(u).path for u in requested}
    assert paths <= {"/", "/.well-known/security.txt"}  # nothing else is touched
    assert status(facts["checks"], "http_redirect") == "pass"
    assert status(facts["checks"], "dmarc") == "fail"
    assert status(facts["checks"], "security_txt") == "pass"
    assert facts["grade"] in "ABCDEF" and 0 < facts["score_percent"] < 100


def test_run_passes_code_grade_to_report():
    f, _ = fake_site()
    seen = []

    @contextmanager
    def stream(**kw):
        seen.append(kw)
        usage = SimpleNamespace(input_tokens=10_000, output_tokens=5_000, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0, server_tool_use=None)
        yield SimpleNamespace(get_final_message=lambda: SimpleNamespace(
            stop_reason="end_turn", model="claude-opus-5-5", usage=usage, content=[SimpleNamespace(type="text", text="# Note C")]))
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    report, usage = seccheck.run({"url": "beispiel.de"}, settings, client=client, fetcher=f, tls_fn=TLS, dns_fn=DNS)
    assert report == "# Note C" and "tools" not in seen[0]
    assert '"grade"' in seen[0]["messages"][0]["content"] and usage["grade"] in "ABCDEF"


def test_security_order_requires_ownership_consent(client):
    path = "/auftrag?service=sicherheits-check"
    with setting(orders_enabled=True):
        page = client.get(path).text
        assert "consent_rechte" in page and "Wettbewerber" not in page
        data = {**FORM, "service": "sicherheits-check", "csrf": csrf(client, path)}
        r = client.post("/auftrag", data=data)
        assert "Pflicht-Häkchen" in r.text and last_order() is None
        r = client.post("/auftrag", data={**data, "consent_rechte": "1"})
    o = last_order()
    assert r.status_code == 303 and o.service == "sicherheits-check" and "rechte" in o.consents
    assert set(__import__("json").loads(o.inputs_json)) <= {"url", "hinweise"}


def test_services_overview(client):
    page = client.get("/auftrag").text
    assert "Sicherheits-Check von außen" in page and "Sieht mich die KI?" in page
