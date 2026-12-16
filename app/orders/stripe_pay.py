"""Stripe Checkout via the REST API. Felix can only create checkout sessions:
the restricted key has no permission for refunds or payouts."""
import hashlib
import hmac
import json
import time

import httpx

from ..config import Settings

API = "https://api.stripe.com/v1"
TOLERANCE_SECONDS = 300


class StripeError(RuntimeError):
    pass


def configured(settings: Settings) -> bool:
    return bool(settings.stripe_secret_key and settings.stripe_webhook_secret)


def create_checkout(settings: Settings, *, order_id: int, token: str, title: str, gross_cents: int,
                    email: str, client: httpx.Client | None = None) -> dict:
    data = {
        "mode": "payment",
        "success_url": f"{settings.base_url}/auftrag/{token}?bezahlt=1",
        "cancel_url": f"{settings.base_url}/auftrag/{token}",
        "customer_email": email,
        "client_reference_id": str(order_id),
        "metadata[order_id]": str(order_id),
        "payment_intent_data[metadata][order_id]": str(order_id),
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "eur",
        "line_items[0][price_data][unit_amount]": str(gross_cents),
        "line_items[0][price_data][product_data][name]": f"Felix KI: {title} (Auftrag #{order_id})",
        "invoice_creation[enabled]": "true",
        "invoice_creation[invoice_data][footer]": "KI-generierte Leistung, vom Betreiber geprüft (Art. 50 KI-VO).",
        "locale": "de",
    }
    if settings.stripe_tax_rate_id:  # inclusive 19 % rate: the invoice shows the VAT line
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
