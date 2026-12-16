"""Parsing of Meta's signed_request (used by the deauthorize and data deletion callbacks).

Docs: https://developers.facebook.com/docs/development/create-an-app/app-dashboard/data-deletion-callback
"""
import base64
import hashlib
import hmac
import json


def _b64decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def parse_signed_request(signed_request: str, app_secret: str) -> dict | None:
    try:
        encoded_sig, payload = signed_request.split(".", 1)
        sig = _b64decode(encoded_sig)
        data = json.loads(_b64decode(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if str(data.get("algorithm", "")).upper() != "HMAC-SHA256":
        return None
    expected = hmac.new(app_secret.encode(), payload.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    return data
