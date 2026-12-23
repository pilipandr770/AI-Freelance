import re

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import WaitlistEntry
from app.orders import mailer
from tests.test_orders import setting


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subj, body: sent.append((to, subj, body)) or True)
    monkeypatch.setattr(mailer, "configured", lambda: True)
    return sent


def _csrf(client, path="/warteliste"):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def _join(client, email="a@example.com", **extra):
    data = {"email": email, "interest": "horoskop", "consent": "1", "csrf": _csrf(client), **extra}
    return client.post("/warteliste", data=data)


def test_double_opt_in_flow(client, mails):
    r = _join(client)
    assert r.status_code == 200 and "Bestätigungs-E-Mail" in r.text
    assert len(mails) == 1 and mails[0][0] == "a@example.com"
    token = re.search(r"t=([\w-]+)", mails[0][2]).group(1)
    with SessionLocal() as db:
        assert db.scalar(select(WaitlistEntry)).confirmed_at is None
    # opening the link only shows a button
    assert "Ja, bitte Bescheid sagen" in client.get(f"/warteliste/bestaetigen?t={token}").text
    with SessionLocal() as db:
        assert db.scalar(select(WaitlistEntry)).confirmed_at is None
    ok = client.post("/warteliste/bestaetigen", data={"t": token, "csrf": _csrf(client, f"/warteliste/bestaetigen?t={token}")})
    assert "Sie sind eingetragen" in ok.text
    with SessionLocal() as db:
        assert db.scalar(select(WaitlistEntry)).confirmed_at is not None
    out = client.post("/warteliste/abmelden", data={"t": token, "csrf": _csrf(client, f"/warteliste/abmelden?t={token}")})
    assert "gelöscht" in out.text
    with SessionLocal() as db:
        assert db.scalar(select(WaitlistEntry)) is None


def test_needs_consent_valid_mail_and_honeypot(client, mails):
    assert "stimmen Sie zu" in client.post("/warteliste", data={"email": "a@example.com", "csrf": _csrf(client)}).text
    assert "gültige" in _join(client, email="kaputt").text
    assert "Bestätigungs-E-Mail" in _join(client, website="http://spam").text  # same answer, nothing stored
    assert mails == []
    with SessionLocal() as db:
        assert db.scalar(select(WaitlistEntry)) is None


def test_second_signup_does_not_reveal_or_duplicate(client, mails):
    _join(client)
    a = _join(client)
    assert "Bestätigungs-E-Mail" in a.text
    with SessionLocal() as db:
        assert len(db.scalars(select(WaitlistEntry)).all()) == 1
    assert len(mails) == 1  # no second mail within the hour


def test_bad_token_and_admin_needs_login(client):
    assert "nicht (mehr) gültig" in client.get("/warteliste/bestaetigen?t=nope").text
    assert client.get("/admin/warteliste").status_code in (302, 303, 401)


def test_home_features_four_offers_rest_folded(client):
    html = client.get("/").text
    top, rest = html.split('<details class="more-offers">')
    assert "Horoskop" in top and "Kundensupport per WhatsApp" in top and "Projekt für den Entwickler" in top and "Sponsoren-Post" in top
    assert "Marktforschung" in rest and "Marktforschung" not in top
    assert 'class="offer-tag">Werbung' in top and "Provision" in top  # the advertisement stays labelled and disclosed


def test_404_page_for_browsers_json_for_api(client):
    html = client.get("/gibt-es-nicht", headers={"accept": "text/html"})
    assert html.status_code == 404 and "Diese Seite gibt es nicht" in html.text
    api = client.get("/gibt-es-nicht")
    assert api.status_code == 404 and api.json() == {"detail": "Not Found"}


def test_canonical_and_json_ld(client):
    home = client.get("/").text
    assert '<link rel="canonical" href="https://felix.example/">' in home and "application/ld+json" in home
    assert '<link rel="canonical" href="https://felix.example/entwickler">' in client.get("/entwickler?art=x").text
