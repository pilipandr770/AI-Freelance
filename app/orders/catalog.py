"""Business services the blogger offers. Only services listed here can be ordered.

Each service is one file in app/orders/services/ (SERVICE + run). Adding a file adds the service everywhere (order
form, start page card, sitemap, llms.txt, the bot's knowledge); deleting it or listing its key in SERVICES_OFF
removes it. Texts may say {name}: it becomes the blogger's name from the persona.
"""
import importlib
import pkgutil

from ..config import Settings, settings as default_settings
from . import services as _pkg


def _named(value, name: str):
    if isinstance(value, str):
        return value.replace("{name}", name)
    if isinstance(value, dict):
        return {k: _named(v, name) for k, v in value.items()}
    if isinstance(value, list):
        return [_named(v, name) for v in value]
    return value


def load(s: Settings | None = None) -> dict:
    from ..persona import current
    s = s or default_settings
    name = current(s).name
    found = []
    for info in pkgutil.iter_modules(_pkg.__path__):
        mod = importlib.import_module(f"{_pkg.__name__}.{info.name}")
        svc = getattr(mod, "SERVICE", None)
        if not svc or svc["key"] in s.services_off:
            continue
        found.append((svc.get("order", 900), svc["key"], {**_named(svc, name), "run": mod.run}))
    return {key: svc for _, key, svc in sorted(found)}


SERVICES = load()
