"""Standard services with a fixed price are payable right after the form; tailored work still needs the owner's price."""
import pytest

from app import knowledge
from app.config import settings
from app.db import SessionLocal
from app.models import Order
from app.orders import mailer
from app.orders.catalog import SERVICES
from tests.test_orders import last_order, setting, submit

INSTANT = {"ki-sichtbarkeit", "sicherheits-check", "ki-testpanel", "barrierefreiheit", "website-waechter"}


@pytest.fixture
def mails(monkeypatch):
    out = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: out.append((to, body)) or True)
    return out


def test_only_the_standard_services_skip_the_price_check():
    assert {k for k, v in SERVICES.items() if v.get("instant_pay")} == INSTANT


def test_customer_can_pay_right_after_the_form(client, mails):
    with setting(orders_enabled=True, stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test"):
        form = client.get("/auftrag?service=ki-sichtbarkeit").text
        assert "Festpreis" in form and "Weiter zur Zahlung" in form and "noch kostenlos" not in form
        r = submit(client)
        page = client.get(r.headers["location"]).text
    order = last_order()
    assert order.status == "quoted" and order.quoted_at is not None and order.paid_at is None
    assert "Jetzt bezahlen" in page and "Ein Mensch prüft jetzt den Preis" not in page
    to_customer = next(b for to, b in mails if to == order.customer_email)
    assert "bezahlen" in to_customer and "Mensch prüft jetzt den Preis" not in to_customer


def test_tailored_services_still_wait_for_the_owner(client):
    with setting(orders_enabled=True):
        form = client.get("/auftrag?service=landingpage").text
    assert "Richtpreis" in form and "Angebot anfragen (noch kostenlos)" in form
    text = knowledge.services_text(settings)
    assert "Festpreis" in text and "Richtpreis" in text


def test_approving_an_old_order_drops_the_vat(logged_in):
    with SessionLocal() as db:
        db.add(Order(token="alt", service="shop-einrichtung", customer_name="E", customer_email="e@beispiel.de",
                     net_cents=6100, vat_cents=1159, gross_cents=7259))
        db.commit()
    with setting(kleinunternehmer=True):
        logged_in.post(f"/admin/orders/{last_order().id}/quote", data={"csrf": logged_in.csrf})
    order = last_order()
    assert (order.status, order.net_cents, order.vat_cents, order.gross_cents) == ("quoted", 6100, 0, 6100)
