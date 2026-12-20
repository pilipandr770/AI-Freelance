"""Kleinunternehmer (§ 19 UStG): no VAT anywhere, the § 19 note on prices, terms and the Stripe invoice."""
from app import knowledge
from app.config import settings
from app.orders import pricing, stripe_pay
from app.orders.catalog import load
from tests.test_orders import setting

PAGES = ["/auftrag", "/auftrag?service=ki-check", "/horoskop", "/gesetze", "/agb", "/llms.txt",
         "/horoskop/bedingungen", "/gesetze/bedingungen"]


def test_vat_rate_and_quote():
    svc = next(iter(load(settings).values()))
    with setting(kleinunternehmer=False, vat_pct=19.0):
        q19 = pricing.quote(svc, settings)
        assert q19.vat_cents > 0 and q19.gross_cents == q19.net_cents + q19.vat_cents
    with setting(kleinunternehmer=True, vat_pct=19.0):
        assert settings.vat_rate == 0
        q = pricing.quote(svc, settings)
        assert q.vat_cents == 0 and q.gross_cents == q.net_cents == q19.net_cents
        assert "§ 19 UStG" in settings.price_note and "USt." not in settings.price_note.replace("Umsatzsteuer", "")


def test_pages_show_no_vat_for_kleinunternehmer(client):
    with setting(kleinunternehmer=True, horoskop_enabled=True, gesetze_enabled=True, orders_enabled=True):
        for path in PAGES:
            text = client.get(path).text
            assert "% USt" not in text and "% Umsatzsteuer" not in text and "MwSt" not in text, path
        assert "§ 19 UStG" in client.get("/agb").text
        assert "§ 19 UStG" in client.get("/auftrag").text
        assert "MwSt" not in knowledge.services_text(settings)


def test_pages_show_vat_by_default(client):
    with setting(kleinunternehmer=False, vat_pct=19.0):
        assert "inkl. 19 % USt." in client.get("/auftrag").text
        assert "inklusive 19 % Umsatzsteuer" in client.get("/agb").text


def test_invoice_footer_and_no_tax_rate():
    sent = {}

    class Fake:
        def post(self, url, data, auth):
            sent.update(data)

            class R:
                status_code = 200

                def json(self):
                    return {"id": "cs_x", "url": "https://checkout.stripe.com/x"}
            return R()

    with setting(kleinunternehmer=True, stripe_tax_rate_id="txr_x"):
        stripe_pay.create_checkout(settings, order_id=1, token="t", title="T", gross_cents=999,
                                   email="a@example.com", client=Fake())
    assert "§ 19 UStG" in sent["invoice_creation[invoice_data][footer]"]
    assert "Art. 50 KI-VO" in sent["invoice_creation[invoice_data][footer]"]
    footer = sent["invoice_creation[invoice_data][footer]"]
    for part in (settings.owner_name, settings.owner_street, settings.owner_city, settings.owner_vat_id):
        assert part and part in footer
    assert "Felix KI Freelancer" in footer and "Leistungsdatum: voraussichtlich" in footer
    assert sent["billing_address_collection"] == "required"  # business order
    assert "line_items[0][tax_rates][0]" not in sent
    with setting(kleinunternehmer=False):
        assert "§ 19" not in stripe_pay.invoice_footer(settings)


def test_private_orders_do_not_ask_for_the_address():
    sent = {}

    class Fake:
        def post(self, url, data, auth):
            sent.update(data)
            return type("R", (), {"status_code": 200, "json": lambda self: {"id": "cs_x", "url": "https://x"}})()

    stripe_pay.create_checkout(settings, order_id=1, token="t", title="T", gross_cents=999, email="a@example.com",
                               client=Fake(), meta_key="horoskop_id", path="horoskop")
    assert "billing_address_collection" not in sent


def test_service_period_on_the_invoice():
    from datetime import date
    assert "18.12.2026 bis 23.12.2026" in stripe_pay.service_period(date(2026, 12, 18))  # Friday: weekend skipped
    assert "01.01.2027 bis 02.07.2027" in stripe_pay.service_period(date(2027, 1, 1), 182)
    assert load(settings)["website-waechter"]["service_days"] == 182
