"""Image generation with Nano Banana through the Gemini Interactions API.

Docs: https://aistudio.google.com/docs/image-generation (REST: POST /v1beta/interactions)
Only a text prompt is sent (no client data, no photos of people). Google adds a SynthID watermark to every image.
The paid tier is required for these models; Google does not use paid-tier data to improve its products.
"""
import base64

import httpx

from .. import usage as api_usage

API = "https://generativelanguage.googleapis.com/v1beta/interactions"

# Felix sets all text himself, so the model only paints. Rules from the project: no real people, no brands.
STYLE_RULES = (
    "Absolutely no text, letters, numbers, captions, logos, watermarks or signatures in the image. "
    "No real or recognizable people, no celebrities, no brand names or trademarks. "
    "Leave calm, uncluttered space in the lower half for overlaid text. "
    "Colour palette: cobalt blue, deep navy and a touch of signal yellow. Modern, clean, friendly editorial look."
)


class ImageError(RuntimeError):
    pass


def _find_image(data) -> str:
    """Return base64 data of the last image in an Interactions (or legacy generateContent) response."""
    if not isinstance(data, dict):
        return ""
    out = data.get("output_image")
    if isinstance(out, dict) and out.get("data"):
        return out["data"]
    found = ""
    for step in data.get("steps") or data.get("outputs") or []:
        for block in (step.get("content") or []) if isinstance(step, dict) else []:
            if isinstance(block, dict) and block.get("type") == "image" and block.get("data"):
                found = block["data"]
        if isinstance(step, dict) and step.get("type") == "image" and step.get("data"):
            found = step["data"]
    if found:
        return found
    for cand in data.get("candidates") or []:  # legacy generateContent shape
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data") or {}
            if inline.get("data"):
                found = inline["data"]
    return found


def generate_image(prompt: str, settings, *, aspect_ratio: str = "4:5", image_size: str = "1K",
                   client: httpx.Client | None = None, reference: bytes | None = None,
                   reference_mime: str = "image/png", rules: str = STYLE_RULES) -> bytes:
    """Return the image bytes (PNG/JPEG). Raises ImageError with Google's message (never the key)."""
    if not settings.gemini_api_key:
        raise ImageError("GEMINI_API_KEY fehlt in .env.")
    http = client or httpx.Client(timeout=180)
    body = {
        "model": settings.gemini_image_model,
        "input": f"{prompt.strip()}\n\n{rules}",
        "response_format": {"type": "image", "mime_type": "image/png",
                            "aspect_ratio": aspect_ratio, "image_size": image_size},
    }
    if reference:  # e.g. Felix's logo, so the character stays recognizable
        body["input"] = [{"type": "text", "text": body["input"]},
                         {"type": "image", "mime_type": reference_mime,
                          "data": base64.b64encode(reference).decode()}]
    headers = {"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json",
               "Api-Revision": settings.gemini_api_revision}
    try:
        resp = http.post(API, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise ImageError(f"Gemini nicht erreichbar: {type(exc).__name__}") from exc
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        err = data.get("error") if isinstance(data, dict) else None
        msg = err.get("message") if isinstance(err, dict) else (err or resp.text[:300])
        raise ImageError(f"Gemini HTTP {resp.status_code}: {msg}")
    b64 = _find_image(data)
    if not b64:
        raise ImageError("Gemini hat kein Bild geliefert (evtl. vom Sicherheitsfilter blockiert).")
    api_usage.record("image", settings.gemini_image_model, settings.gemini_image_usd, settings, provider="gemini", units=1)
    try:
        return base64.b64decode(b64)
    except ValueError as exc:
        raise ImageError("Gemini-Bild nicht lesbar.") from exc
