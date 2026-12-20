"""Stripe Checkout via the REST API. Felix can only create checkout sessions:
the restricted key has no permission for refunds or payouts."""
import hashlib
import hmac
import json
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from ..config import Settings

API = "https://api.stripe.com/v1"
TOLERANCE_SECONDS = 300


class StripeError(RuntimeError):
    pass


def configured(settings: Settings) -> bool:
    return bool(settings.stripe_secret_key and settings.stripe_webhook_secret)


def service_period(today: date, days: int | None = None) -> str:
    """Customers pay first and Stripe closes the invoice at once, so the delivery day is still an estimate:
    three working days, or `days` calendar days for services that run longer."""
    end = today
    if days:
        end += timedelta(days=days)
    else:
        left = 3
        while left:
            end += timedelta(days=1)
            left -= end.weekday() < 5
    return f"Leistungsdatum: voraussichtlich {today:%d.%m.%Y} bis {end:%d.%m.%Y} (Bezahlung im Voraus)."


def invoice_footer(settings: Settings, service_days: int | None = None) -> str:
    """Felix sets the footer per invoice, which replaces the default footer from the Stripe settings,
    so the legally required § 19 note has to be here. Stripe prints only the shop name as the sender, but an invoice
    needs the full name and address of the business owner (§§ 33, 34a UStDV)."""
    text = "KI-generierte Leistung, vom Betreiber geprüft (Art. 50 KI-VO)."
    if settings.kleinunternehmer:
        text = "Gemäß § 19 UStG wird keine Umsatzsteuer berechnet (Kleinunternehmerregelung). " + text
    sender = f"Leistungserbringer: {settings.owner_name} (Projekt „Felix KI Freelancer“), {settings.owner_street}, {settings.owner_city}"
    if settings.owner_vat_id:
        sender += f", USt-IdNr. {settings.owner_vat_id}"
    period = service_period(datetime.now(ZoneInfo("Europe/Berlin")).date(), service_days)
    return f"{sender}.\n{period}\n{text}"


def create_checkout(settings: Settings, *, order_id: int, token: str, title: str, gross_cents: int,
                    email: str, client: httpx.Client | None = None, meta_key: str = "order_id",
                    path: str = "auftrag", product_name: str = "",
                    service_days: int | None = None) -> dict:
    """meta_key/path/product_name let other order types (horoscope) reuse this: the webhook tells them apart
    by the metadata key."""
    data = {
        "mode": "payment",
        "success_url": f"{settings.base_url}/{path}/{token}?bezahlt=1",
        "cancel_url": f"{settings.base_url}/{path}/{token}",
        "customer_email": email,
        "client_reference_id": f"{meta_key}:{order_id}" if meta_key != "order_id" else str(order_id),
        f"metadata[{meta_key}]": str(order_id),
        f"payment_intent_data[metadata][{meta_key}]": str(order_id),
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "eur",
        "line_items[0][price_data][unit_amount]": str(gross_cents),
        "line_items[0][price_data][product_data][name]": product_name or f"Felix KI: {title} (Auftrag #{order_id})",
        "invoice_creation[enabled]": "true",
        "invoice_creation[invoice_data][footer]": invoice_footer(settings, service_days),
        "locale": "de",
    }
    if meta_key == "order_id":  # business customers need their full address on the invoice
        data["billing_address_collection"] = "required"
    if settings.stripe_tax_rate_id and not settings.kleinunternehmer:  # inclusive 19 % rate: the invoice shows the VAT line
        data["line_items[0][tax_rates][0]"] = settings.stripe_tax_rate_id
    http = client or httpx.Client(timeout=20)
    r = http.post(f"{API}/checkout/sessions", data=data, auth=(settings.stripe_secret_key, ""))
    if r.status_code >= 400:
        raise StripeError(r.json().get("error", {}).get("message", r.text)[:300])
    return r.json()


def verify_webhook(payload: bytes, sig_header: str, secret: str, now: float | None = None) -> dict:
    """Checks the Stripe-Signature header (HMAC-SHA256 over 't.payload') and returns the event."""
    parts = {}
    for item in (sig_header or "").split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        ts = int(parts["t"][0])
    except (KeyError, ValueError) as exc:
        raise StripeError("invalid signature header") from exc
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in parts.get("v1", [])):
        raise StripeError("bad signature")
    if abs((now or time.time()) - ts) > TOLERANCE_SECONDS:
        raise StripeError("timestamp outside tolerance")
    return json.loads(payload)
