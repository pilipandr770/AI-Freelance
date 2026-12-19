import logging
import re
from datetime import timedelta

import pytest

from app import konto
from app.db import SessionLocal
from app.models import CustomerLogin, GesetzeOrder, HoroskopOrder, Order, utcnow
from app.orders import mailer
from tests.conftest import csrf_of

ERIKA = "erika@beispiel.de"


@pytest.fixture(autouse=True)
def mails(monkeypatch):
    out = []
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: out.append((to, subject, body)) or True)
    with SessionLocal() as db:
        db.add(Order(token="tok-order", service="ki-sichtbarkeit", customer_name="Erika", customer_email=ERIKA,
                     status="delivered", gross_cents=4900))
        db.add(HoroskopOrder(token="tok-horo", ref="r1", customer_name="Erika", customer_email=ERIKA, status="new"))
        db.add(GesetzeOrder(token="tok-law", customer_name="Erika", customer_email=ERIKA, status="paid"))
        db.add(Order(token="tok-other", service="ki-sichtbarkeit", customer_name="Max", customer_email="max@beispiel.de"))
        db.add(HoroskopOrder(token="tok-erased", ref="r2", customer_name="(gelöscht)", customer_email="", status="delivered"))
        db.commit()
    return out


def ask(client, email=ERIKA):
    return client.post("/konto", data={"email": email, "csrf": csrf_of(client)})


def code_in(mail) -> str:
    return re.search(r"/konto/anmelden\?code=([\w-]+)", mail[2]).group(1)


def confirm(client, code):
    return client.post("/konto/anmelden", data={"code": code, "csrf": csrf_of(client)})


def test_login_link_shows_only_own_orders_and_works_once(client, mails):
    assert ask(client, "  Erika@Beispiel.de ").status_code == 200
    assert [m[0] for m in mails] == [ERIKA]
    code = code_in(mails[0])
    with SessionLocal() as db:
        assert code not in db.query(CustomerLogin).one().code_hash  # only a hash is stored
    for _ in range(2):  # a mail scanner opening the link does not use it up
        assert "Jetzt anmelden" in client.get(f"/konto/anmelden?code={code}").text
    r = confirm(client, code)
    assert r.status_code == 303 and r.headers["location"] == "/konto"
    page = client.get("/konto")
    for link in ("/auftrag/tok-order", "/horoskop/tok-horo", "/gesetze/tok-law"):
        assert f'href="{link}"' in page.text
    assert "tok-other" not in page.text and "tok-erased" not in page.text
    assert "Geliefert" in page.text and "Wartet auf Zahlung" in page.text
    assert page.headers["cache-control"] == "no-store" and page.headers["x-robots-tag"] == "noindex"
    client.post("/konto/abmelden", data={"csrf": csrf_of(client)})
    assert "tok-order" not in client.get("/konto").text
    assert "abgelaufen oder wurde schon benutzt" in confirm(client, code).text
    assert "tok-order" not in client.get("/konto").text


def test_unknown_address_gets_same_answer_and_no_mail(client, mails):
    strip = lambda html: re.sub(r'value="[^"]*"', "", html)  # noqa: E731
    known, unknown = ask(client), ask(client, "fremd@beispiel.de")
    assert strip(known.text) == strip(unknown.text) and known.status_code == unknown.status_code
    assert [m[0] for m in mails] == [ERIKA]
    assert "gültige E-Mail-Adresse" in ask(client, "unsinn").text
    ask(client, "")
    assert len(mails) == 1


def test_expired_or_made_up_link_and_session_age(client, mails):
    ask(client)
    with SessionLocal() as db:
        db.query(CustomerLogin).one().expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    for code in (code_in(mails[0]), "erfunden", ""):
        assert "abgelaufen" in client.get(f"/konto/anmelden?code={code}").text
        assert confirm(client, code).status_code == 200
    ask(client)
    confirm(client, code_in(mails[1]))
    assert "tok-order" in client.get("/konto").text
    old, konto.SESSION_HOURS = konto.SESSION_HOURS, -1
    try:
        assert "tok-order" not in client.get("/konto").text
    finally:
        konto.SESSION_HOURS = old


def test_old_links_are_deleted(client, mails):
    ask(client)
    konto.purge_old()
    with SessionLocal() as db:
        row = db.query(CustomerLogin).one()
        row.created_at = utcnow() - timedelta(days=1, minutes=1)
        db.commit()
    konto.purge_old()
    with SessionLocal() as db:
        assert db.query(CustomerLogin).count() == 0


def test_rate_limit_csrf_and_no_admin_rights(client, mails):
    for _ in range(5):
        ask(client)
    assert len(mails) == konto.MAX_LINKS_PER_EMAIL_HOUR
    assert client.post("/konto", data={"email": ERIKA, "csrf": "x"}).status_code == 400
    assert client.post("/konto/anmelden", data={"code": code_in(mails[0]), "csrf": "x"}).status_code == 400
    confirm(client, code_in(mails[0]))
    r = client.get("/admin/orders")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_without_mail_settings(client, monkeypatch):
    monkeypatch.setattr(mailer, "configured", lambda: False)
    assert "gerade nicht verfügbar" in client.get("/konto").text
    assert ask(client).status_code == 503


def test_secret_links_stay_out_of_the_access_log():
    flt = next(f for f in logging.getLogger("uvicorn.access").filters if type(f).__name__ == "_StripQuery")
    for path, shown in (("/horoskop/tok/horoskop.pdf", "/horoskop/…/horoskop.pdf"), ("/gesetze/tok", "/gesetze/…"),
                        ("/auftrag/tok", "/auftrag/…"), ("/horoskop/bedingungen", "/horoskop/bedingungen"),
                        ("/konto/anmelden?code=geheim", "/konto/anmelden?…")):
        rec = logging.LogRecord("uvicorn.access", 20, "", 0, "", ("1.2.3.4", "GET", path, "1.1", 200), None)
        flt.filter(rec)
        assert rec.args[2] == shown


def test_privacy_policy_names_the_mail_provider(client):
    page = client.get("/datenschutz").text
    assert "Zoho Corporation GmbH" in page and "Gmail" not in page
