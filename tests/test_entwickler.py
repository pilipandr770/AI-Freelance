import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import entwickler as e
from app import knowledge
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import ProjectRequest, Setting
from app.orders import mailer

FORM = {"art": "website", "ziel": "Neue Seite", "muss": "Termine\nKontakt", "name": "Eva Muster", "email": "Eva@firma.de"}


@pytest.fixture
def desk(monkeypatch):
    sent, seen = [], []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)))
    app.state.owner_notifier = lambda text: sent.append(("telegram", text, ""))
    app.state.brief_assistant = lambda turns, brief: seen.append((turns, brief)) or {
        "reply": "Wer benutzt es?", "brief": {"ziel": "x"}, "done": False}
    e._calls.clear()
    with SessionLocal() as db:
        db.add(Setting(key=e.SWITCH, value="1"))
        db.commit()
    yield SimpleNamespace(sent=sent, seen=seen)
    app.state.owner_notifier = app.state.brief_assistant = None


def token(client):
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/entwickler").text).group(1)


def rows():
    with SessionLocal() as db:
        return db.query(ProjectRequest).all()


def chat(client, text="Hallo", csrf=None, **extra):
    return client.post("/entwickler/assistent", json={"csrf": csrf, "messages": [{"role": "user", "text": text}], **extra})


def test_closed_page_shows_services_and_mail_but_no_form(client, logged_in):
    from fastapi.testclient import TestClient
    visitor = TestClient(app, follow_redirects=False)
    html = visitor.get("/entwickler").text
    assert "Neue Website statt der alten" in html and "mailto:" in html and "data-brief" not in html
    assert "Nur du als Betreiber" in logged_in.get("/entwickler").text
    visitor.get("/admin/login")
    csrf = re.search(r'name="csrf" value="([^"]+)"', visitor.get("/admin/login").text).group(1)
    assert visitor.post("/entwickler", data={**FORM, "csrf": csrf}).status_code == 403
    assert chat(visitor, csrf=csrf).status_code == 503 and not rows()


def test_request_is_stored_and_shown_once(client, desk):
    csrf = token(client)
    assert client.post("/entwickler", data=FORM).status_code == 400  # no CSRF token
    r = client.post("/entwickler", data={**FORM, "csrf": csrf, "muss": "<script>x</script>"})
    assert r.status_code == 303 and len(rows()) == 1 and rows()[0].email == "eva@firma.de"
    html = client.get("/entwickler").text
    assert "angekommen" in html and "&lt;script&gt;" in html
    assert "angekommen" not in client.get("/entwickler").text
    to_client = next(m for m in desk.sent if m[0] == "eva@firma.de")
    assert "Eva" not in to_client[2] and "script" not in to_client[2]  # nothing the sender wrote
    assert not any("Eva" in "".join(m[1:]) for m in desk.sent)


def test_bad_input_keeps_the_text_and_bots_are_ignored(client, desk):
    csrf = token(client)
    r = client.post("/entwickler", data={**FORM, "csrf": csrf, "email": "falsch"})
    assert r.status_code == 400 and "Termine" in r.text and "E-Mail-Adresse" in r.text
    assert client.post("/entwickler", data={**FORM, "csrf": csrf, "ziel": " "}).status_code == 400
    client.post("/entwickler", data={**FORM, "csrf": csrf, "website_hp": "x"})
    assert not rows()


def test_assistant_gets_only_the_brief_and_has_limits(client, desk, monkeypatch):
    csrf = token(client)
    assert chat(client).status_code == 400  # no CSRF token
    r = chat(client, csrf=csrf, brief={"ziel": "alt", "name": "Eva", "email": "e@x.de"})
    assert r.json()["reply"] == "Wer benutzt es?" and desk.seen[0][1] == {"ziel": "alt"}
    assert chat(client, text="  ", csrf=csrf).status_code == 400
    monkeypatch.setattr(e, "PER_HOUR", 1)
    assert chat(client, csrf=csrf).status_code == 429
    monkeypatch.setattr(e, "PER_HOUR", 60)
    app.state.brief_assistant = lambda turns, brief: 1 / 0
    assert chat(client, csrf=csrf).status_code == 502


def test_answer_is_reduced_to_known_fields():
    data = {"antwort": "Gut", "felder": {"art": "ki", "muss": ["a", "b"], "email": "x", "termin": "bis\nMai", "ziel": None},
            "fertig": True}
    msg = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(data))])
    calls = []
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=lambda **k: calls.append(k) or msg)))
    out = e.ask([{"role": "user", "text": "Hallo"}], {}, client)
    assert out == {"reply": "Gut", "done": True, "brief": {"art": "ki", "muss": "a\nb", "termin": "bis Mai"}}
    assert "Nenne keine Preise" in calls[0]["system"] and '{"antwort"' in calls[0]["system"]
    assert "art" not in e.clean_brief({"art": ["website"]})


def test_owner_manages_requests_and_old_ones_go(client, desk, logged_in):
    c = logged_in
    c.post("/entwickler", data={**FORM, "csrf": token(c)})
    row = rows()[0]
    assert "Eva Muster" in c.get("/admin/anfragen").text and "Termine" in c.get(f"/admin/anfragen/{row.id}").text
    c.post(f"/admin/anfragen/{row.id}", data={"status": "won", "note": "Anruf", "csrf": c.csrf})
    assert (rows()[0].status, rows()[0].note) == ("won", "Anruf")

    def age(days):
        with SessionLocal() as db:
            db.get(ProjectRequest, row.id).created_at = datetime.now(timezone.utc) - timedelta(days=days)
            db.commit()
        return e.purge_old()
    assert age(400) == 0 and age(1100) == 1
    c.post("/entwickler", data={**FORM, "csrf": c.csrf})
    new = rows()[0].id
    assert c.post(f"/admin/anfragen/{new}/delete", data={"csrf": c.csrf}).status_code == 400
    c.post(f"/admin/anfragen/{new}/delete", data={"csrf": c.csrf, "sure": "1"})
    assert not rows()
    c.post("/admin/anfragen/switch", data={"on": "0", "csrf": c.csrf})
    with SessionLocal() as db:
        assert not e.is_open(db)


def test_bot_knows_the_page_and_visitors_find_it(client):
    text = knowledge.services_text(settings)
    assert "/entwickler" in text and "Abläufe automatisieren" in text
    for path in ("/", "/kontakt", "/datenschutz", "/llms.txt", "/sitemap.xml"):
        assert "/entwickler" in client.get(path).text, path
    assert client.get("/admin/anfragen").status_code == 303
