"""Price = (API cost x 1.5 + server + review time) + margin + VAT. Computed by code, approved by the owner."""
import math
from dataclasses import asdict, dataclass

from ..config import Settings

# USD per million tokens (Anthropic list prices, checked 2026-12). Unknown models fall back to the Opus price.
MODEL_PRICES_USD = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
WEB_SEARCH_USD = 0.01  # per search request
API_BUFFER = 1.5


def api_cost_usd(model: str, input_tokens: int, output_tokens: int, web_searches: int = 0,
                 cache_read_tokens: int = 0, cache_write_tokens: int = 0) -> float:
    p_in, p_out = MODEL_PRICES_USD.get(model, MODEL_PRICES_USD["claude-opus-5-5"])
    return (input_tokens * p_in + cache_write_tokens * p_in * 1.25 + cache_read_tokens * p_in * 0.1
            + output_tokens * p_out) / 1_000_000 + web_searches * WEB_SEARCH_USD


@dataclass
class Quote:
    api_eur: float          # estimated API cost (already x1.5)
    server_eur: float
    review_eur: float
    margin_eur: float
    net_cents: int
    vat_cents: int
    gross_cents: int

    def as_dict(self) -> dict:
        return asdict(self)


def quote(service: dict, settings: Settings, model: str | None = None) -> Quote:
    model = model or settings.claude_model
    usd = api_cost_usd(model, service["est_input_tokens"], service["est_output_tokens"], service.get("est_web_searches", 0))
    api_eur = usd * settings.usd_eur * API_BUFFER
    server_eur = service["server_eur"]
    review_eur = service["review_minutes"] / 60 * settings.review_hourly_eur
    base = api_eur + server_eur + review_eur
    margin_eur = base * settings.margin_pct / 100
    net_cents = int(math.ceil(base + margin_eur)) * 100  # round up to whole euros
    return Quote(round(api_eur, 2), server_eur, round(review_eur, 2), round(margin_eur, 2),
                 *with_vat(net_cents, settings))


def with_vat(net_cents: int, settings: Settings) -> tuple[int, int, int]:
    vat = int(round(net_cents * settings.vat_rate / 100))
    return net_cents, vat, net_cents + vat


def eur(cents: int) -> str:
    """German money format: 1.234,50 €"""
    s = f"{cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"
