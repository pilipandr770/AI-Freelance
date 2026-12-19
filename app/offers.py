"""Own offers outside the business catalog (e.g. horoscope, lawyer preparation), each a package app/<key>/ with
offer.py (OFFER: card, description for the bot, price and on/off settings, payment metadata key) and routes.py
(pages, payment handling, optional purge_old / recover_stale housekeeping).

An offer is installed when its package has offer.py and its key is not in SERVICES_OFF. Installed offers get their
routes mounted, a card on the start page, a place in the bot's knowledge and their Stripe payments routed to them.
"""
import importlib
import logging
import pkgutil
from pathlib import Path

from .config import Settings, settings as default_settings

log = logging.getLogger("felix.offers")
APP = Path(__file__).resolve().parent


def installed(s: Settings | None = None) -> list[dict]:
    from .persona import current
    s = s or default_settings
    name = current(s).name
    out = []
    for info in pkgutil.iter_modules([str(APP)]):
        if not info.ispkg or not (APP / info.name / "offer.py").is_file():
            continue
        offer = importlib.import_module(f"app.{info.name}.offer").OFFER
        if offer["key"] in s.services_off:
            continue
        out.append({**{k: (v.replace("{name}", name) if isinstance(v, str) else v) for k, v in offer.items()},
                    "package": info.name})
    return sorted(out, key=lambda o: (o.get("order", 900), o["key"]))


def price_cents(offer: dict, s: Settings | None = None) -> int:
    return int(getattr(s or default_settings, offer["price_setting"]))


def selling(offer: dict, s: Settings | None = None) -> bool:
    return bool(getattr(s or default_settings, offer["selling_setting"]))


def routes(offer: dict):
    return importlib.import_module(f"app.{offer['package']}.routes")


def mount() -> None:
    """Called at the end of app.main: importing routes.py registers the offer's pages."""
    for offer in installed():
        routes(offer)


def stripe_handler(metadata: dict):
    """The handle_stripe_event of the offer whose metadata key is in this Stripe session, else None."""
    for offer in installed():
        if (metadata or {}).get(offer["stripe_meta"]):
            return routes(offer).handle_stripe_event
    return None


def housekeeping() -> None:
    for offer in installed():
        mod = routes(offer)
        for name in ("recover_stale", "purge_old"):
            fn = getattr(mod, name, None)
            if fn:
                try:
                    fn()
                except Exception:
                    log.exception("%s.%s failed", offer["key"], name)
