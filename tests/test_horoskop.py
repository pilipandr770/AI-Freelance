import re
from types import SimpleNamespace

import httpx
import pytest

from app import horoskop
from app.config import settings


@pytest.fixture
def on(monkeypatch):
    old = (settings.astrolog_api_url, settings.astrolog_api_key)
    object.__setattr__(settings, "astrolog_api_url", "https://astro.example")
    object.__setattr__(settings, "astrolog_api_key", "k3y")
    horoskop._sent.clear()
    calls = []

    def fake_request(method, url, timeout=None, headers=None, **kw):
        calls.append((method, url, headers, kw))
        req = httpx.Request(method, url)
        if url.endswith("/api/web/messages"):
            return httpx.Response(200, request=req, json={"busy": False, "messages": [
                {"id": 3, "kind": "text", "text": "Привет! Когда ты родился?"},
                {"id": 4, "kind": "document", "text": "", "filename": "x.pdf"}]})
        if "/api/web/file/" in url:
            return httpx.Response(200, request=req, content=b"%PDF-1.4 x")
        return httpx.Response(202, request=req, json={"ok": True})

    monkeypatch.setattr(horoskop.httpx, "request", fake_request)
    yield calls
    object.__setattr__(settings, "astrolog_api_url", old[0])
    object.__setattr__(settings, "astrolog_api_key", old[1])


def _csrf(client):
    html = client.get("/horoskop").text
    return re.search(r'data-csrf="([^"]+)"', html).group(1)


def test_page_without_configuration_says_soon(client):
    html = client.get("/horoskop").text
    assert "bald hier verfügbar" in html and "data-horo-form" not in html
    assert client.post("/horoskop/nachricht", json={"text": "hi"}).status_code == 404


def test_chat_needs_consent_and_csrf(client, on):
    csrf = _csrf(client)
    assert client.post("/horoskop/nachricht", json={"text": "hi"}, headers={"X-CSRF": csrf}).status_code == 400
    assert client.post("/horoskop/start", json={"zustimmung": True, "widerruf": True}, headers={"X-CSRF": "bad"}).status_code == 400
    assert client.post("/horoskop/start", json={"zustimmung": False}, headers={"X-CSRF": csrf}).status_code == 400
    r = client.post("/horoskop/start", json={"zustimmung": True, "widerruf": True}, headers={"X-CSRF": csrf})
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower()
    assert client.post("/horoskop/nachricht", json={"text": "hi"}, headers={"X-CSRF": "bad"}).status_code == 400
    assert on == []


def test_messages_go_to_the_astrolog_with_the_key_and_replies_come_back(client, on):
    csrf = _csrf(client)
    client.post("/horoskop/start", json={"zustimmung": True, "widerruf": True}, headers={"X-CSRF": csrf})
    vid = client.cookies.get(horoskop.COOKIE)
    r = client.post("/horoskop/nachricht", json={"text": "Хочу гороскоп"}, headers={"X-CSRF": csrf})
    assert r.status_code == 200
    method, url, headers, kw = on[-1]
    assert url == "https://astro.example/api/web/message" and headers == {"X-Web-Key": "k3y"}
    assert kw["json"] == {"session": vid, "text": "Хочу гороскоп"}
    data = client.get("/horoskop/nachrichten?after=2").json()
    assert [m["kind"] for m in data["messages"]] == ["text", "document"]
    assert on[-1][3]["params"] == {"session": vid, "after": 2}
    pdf = client.get("/horoskop/datei/4")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert 'data-started="1"' in client.get("/horoskop").text


def test_long_texts_and_floods_are_refused(client, on):
    csrf = _csrf(client)
    client.post("/horoskop/start", json={"zustimmung": True, "widerruf": True}, headers={"X-CSRF": csrf})
    h = {"X-CSRF": csrf}
    assert client.post("/horoskop/nachricht", json={"text": "x" * 1001}, headers=h).status_code == 400
    for _ in range(horoskop.MAX_PER_HOUR):
        assert client.post("/horoskop/nachricht", json={"text": "hallo"}, headers=h).status_code == 200
    assert client.post("/horoskop/nachricht", json={"text": "hallo"}, headers=h).status_code == 429


def test_astrolog_down_gives_a_clear_error(client, on, monkeypatch):
    csrf = _csrf(client)
    client.post("/horoskop/start", json={"zustimmung": True, "widerruf": True}, headers={"X-CSRF": csrf})

    def boom(*a, **k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(horoskop.httpx, "request", boom)
    r = client.post("/horoskop/nachricht", json={"text": "hallo"}, headers={"X-CSRF": csrf})
    assert r.status_code == 502 and "nicht erreichbar" in r.json()["detail"]


def test_privacy_page_and_services_mention_the_horoscope(client):
    assert "5c. Horoskop-Chat" in client.get("/datenschutz").text
    html = client.get("/auftrag").text
    assert "/horoskop" in html and "9,99" in html


def test_landing_links_the_horoscope_only_when_configured(client, on):
    assert 'href="/horoskop"' in client.get("/").text


def test_start_needs_withdrawal_consent_too(client):
    from app.horoskop import enabled  # noqa: F401
    from app.config import settings
    object.__setattr__(settings, "astrolog_api_url", "https://astro.example")
    object.__setattr__(settings, "astrolog_api_key", "k")
    try:
        import re
        csrf = re.search(r'data-csrf="([^"]+)"', client.get("/horoskop").text).group(1)
        r = client.post("/horoskop/start", json={"zustimmung": True}, headers={"X-CSRF": csrf})
        assert r.status_code == 400
        r = client.post("/horoskop/start", json={"zustimmung": True, "widerruf": True}, headers={"X-CSRF": csrf})
        assert r.status_code == 200
    finally:
        object.__setattr__(settings, "astrolog_api_url", "")
        object.__setattr__(settings, "astrolog_api_key", "")


def test_terms_page_has_withdrawal_notice(client):
    page = client.get("/horoskop/bedingungen").text
    assert "Widerrufsbelehrung" in page and "§ 356" in page and "9,99" in page
