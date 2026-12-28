import base64
import hashlib
import hmac
import json

import pytest


@pytest.mark.parametrize("path", ["/", "/impressum", "/datenschutz", "/nutzungsbedingungen", "/datenloeschung",
                                  "/kontakt", "/healthz"])
def test_public_pages_open(client, path):
    r = client.get(path)
    assert r.status_code == 200


def test_head_supported_for_uptime_monitors(client):
    assert client.head("/").status_code == 200
    assert client.head("/healthz").status_code == 200


def test_static_assets_are_versioned(client):
    html = client.get("/").text
    assert "/static/style.css?v=" in html


def test_social_icons_soon_and_linked(client, monkeypatch):
    from app.config import settings
    html = client.get("/").text
    assert "icons.svg" in html and "kommt bald" in html and 'href="https://www.instagram.com' not in html
    monkeypatch.setattr(type(settings), "socials", property(lambda self: [
        {"icon": "instagram", "name": "Instagram", "url": "https://www.instagram.com/felix.die.ki"}]))
    html = client.get("/").text
    assert 'href="https://www.instagram.com/felix.die.ki"' in html


def test_ai_disclosure_and_impressum(client):
    assert "Felix ist eine KI" in client.get("/").text
    home = client.get("/").text
    assert "hero-felix.webp" in home and "Mitmachen" in home and "10 % von jedem Gewinn" in home
    imp = client.get("/impressum").text
    assert "Andrii Pylypchuk" in imp and "DE456902445" in imp


def test_security_headers(client):
    r = client.get("/")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


def _signed(payload: dict, secret: str) -> str:
    enc = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    sig = hmac.new(secret.encode(), enc.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).rstrip(b"=").decode() + "." + enc


def test_meta_data_deletion_callback(client):
    r = client.post("/meta/data-deletion",
                    data={"signed_request": _signed({"algorithm": "HMAC-SHA256", "user_id": "42"}, "metasecret")})
    assert r.status_code == 200
    body = r.json()
    assert body["url"].startswith("https://felix.example/datenloeschung?code=")
    status = client.get(f"/datenloeschung?code={body['confirmation_code']}").text
    assert "abgeschlossen" in status


def test_meta_callback_rejects_bad_signature(client):
    r = client.post("/meta/data-deletion",
                    data={"signed_request": _signed({"algorithm": "HMAC-SHA256", "user_id": "42"}, "wrong")})
    assert r.status_code == 400
    r = client.post("/meta/deauthorize", data={"signed_request": "garbage"})
    assert r.status_code == 400


def test_threads_callbacks_accept_threads_secret(client):
    payload = {"algorithm": "HMAC-SHA256", "user_id": "777"}
    r = client.post("/meta/deauthorize", data={"signed_request": _signed(payload, "threadssecret")})
    assert r.status_code == 200
    r = client.post("/meta/data-deletion", data={"signed_request": _signed(payload, "threadssecret")})
    assert r.status_code == 200
    status = client.get(f"/datenloeschung?code={r.json()['confirmation_code']}").text
    assert "abgeschlossen" in status


def test_access_log_hides_query_string():
    import logging
    from app.main import _StripQuery
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:1", "GET", "/admin/oauth/x/callback?code=secret&state=s", "1.1", 303), None)
    _StripQuery().filter(rec)
    assert "secret" not in rec.getMessage() and "/admin/oauth/x/callback" in rec.getMessage()


def test_home_is_cinematic_and_says_where_felix_answers(client):
    home = client.get("/").text
    assert '<body class="cine">' in home
    assert "Wo Sie mit mir sprechen können" in home
    assert "Instagram" in home and "Hier gibt es nur Beiträge" in home
    assert "KI-Antworten" in home  # X and LinkedIn: posts only
    assert client.get("/impressum").text.count('class="cine"') == 0  # legal pages keep the light layout


def test_no_pixel_no_banner_and_strict_csp(client):
    r = client.get("/")
    assert "cookie-banner" not in r.text and "fbevents" not in r.text
    assert "connect.facebook.net" not in r.headers["content-security-policy"]
    assert "Wir verwenden keine Analyse- oder Werbe-Tracker" in client.get("/datenschutz").text


def test_pixel_only_behind_consent_banner(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(type(settings), "meta_pixel_id", property(lambda self: "123456789"), raising=False)
    r = client.get("/")
    assert 'id="cookie-banner"' in r.text and 'data-pixel="123456789"' in r.text
    assert 'data-consent="no"' in r.text and 'data-consent="yes"' in r.text
    assert "fbevents.js" not in r.text and "fbq(" not in r.text  # nothing loads before the visitor agrees
    assert "script-src 'self' https://connect.facebook.net" in r.headers["content-security-policy"]
    d = client.get("/datenschutz").text
    assert 'id="meta-pixel"' in d and "Art. 26 DSGVO" in d
    assert "fbevents.js" in client.get("/static/js/consent.js").text


def test_og_image_is_1200x630(client):
    from io import BytesIO
    from PIL import Image
    assert Image.open(BytesIO(client.get("/static/felix-og.jpg").content)).size == (1200, 630)
    assert "/static/felix-og.jpg" in client.get("/").text


def test_sitemap_lists_offer_only_while_it_sells(client):
    from app.config import settings
    old = settings.songs_enabled
    try:
        object.__setattr__(settings, "songs_enabled", False)
        assert "/lied<" not in client.get("/sitemap.xml").text
        object.__setattr__(settings, "songs_enabled", True)
        assert "/lied<" in client.get("/sitemap.xml").text
    finally:
        object.__setattr__(settings, "songs_enabled", old)
