"""The blogger's persona, read from a folder outside the code (persona/<name>/persona.md).

The header (between the first two "---" lines) holds a few simple `key: value` fields, the rest is the role text in
the blogger's own words. Code never hard-codes who the blogger is: it asks this module.
"""
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .config import Settings, settings as default_settings

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Persona:
    name: str
    role: str  # Markdown, first person, with {owner} {email} {base} {saved} {goal} placeholders
    meta: dict = field(default_factory=dict)

    def name_in(self, lang: str) -> str:
        return self.meta.get(f"name_{lang}") or self.name

    def operator(self, lang: str) -> str:
        defaults = {"de": "mein Betreiber", "en": "my operator", "ru": "мой оператор", "uk": "мій оператор"}
        return self.meta.get(f"operator_{lang}") or defaults.get(lang, defaults["en"])

    @property
    def female(self) -> bool:
        return self.meta.get("gender", "m").lower().startswith("f")

    @property
    def tagline(self) -> str:
        return self.meta.get("tagline") or f"{self.name} ist eine KI."

    def role_text(self, s: Settings) -> str:
        def num(v) -> str:
            return f"{v:,}".replace(",", ".")
        values = {"{owner}": s.owner_name, "{email}": s.owner_email, "{base}": s.base_url,
                  "{saved}": num(s.frieda_saved_eur), "{goal}": num(s.frieda_goal_eur)}
        text = self.role
        for k, v in values.items():
            text = text.replace(k, str(v))
        return text


def parse(text: str) -> Persona:
    meta: dict[str, str] = {}
    body = text
    lines = text.lstrip("\ufeff").splitlines()
    if lines and lines[0].strip() == "---" and "---" in (l.strip() for l in lines[1:]):
        end = next(i for i, l in enumerate(lines[1:], 1) if l.strip() == "---")
        head, body = lines[1:end], "\n".join(lines[end + 1:])
        for line in head:
            line = line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    name = meta.get("name", "").strip()
    if not name:
        raise ValueError("persona.md: 'name' fehlt im Kopf")
    return Persona(name=name, role=body.strip(), meta=meta)


def folder(s: Settings) -> Path:
    return Path(s.persona_dir) if s.persona_dir else ROOT / "persona" / (s.persona or "felix")


@lru_cache(maxsize=4)
def _load(path: str) -> Persona:
    return parse((Path(path) / "persona.md").read_text(encoding="utf-8"))


def current(s: Settings | None = None) -> Persona:
    return _load(str(folder(s or default_settings)))
