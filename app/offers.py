"""Extra offers outside the order catalog (private customers). Each one is a package with its own app/<name>/offer.py
that holds its description for the persona, its card and its switches, so it is added or removed as a whole.

OFFERS_ENABLED (default "horoskop,gesetze") lists the active packages. An offer file defines OFFER:
  title, path, how (what Felix tells about it), card=(icon, title, text), price (setting name, in cents),
  enabled (setting name of the sale switch).
"""
import importlib
import logging

from .config import settings

log = logging.getLogger("felix.offers")


def active() -> list[dict]:
    names = [n.strip() for n in settings.offers_enabled.split(",") if n.strip()]
    out = []
    for name in names:
        try:
            module = importlib.import_module(f"app.{name}.offer")
        except ImportError:
            log.warning("offer package %s has no offer.py", name)
            continue
        out.append({"key": name, **module.OFFER})
    return out


def is_active(name: str) -> bool:
    return name in [n.strip() for n in settings.offers_enabled.split(",") if n.strip()]
