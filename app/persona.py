"""Loads the persona: WHO speaks (name, role, story, goal, developer). Files only, no code.

A persona is a folder with persona.toml (name, role) and Markdown files (persona.md, story.md, owner.md; every *.md in
the folder is used, in file name order). Texts may use {owner} {email} {base} {saved} {goal} {name}. The default is
app/personas/felix; PERSONA_DIR points to another folder (e.g. a mounted volume), so a new persona needs no code change.
The fixed rules (AI Act, safety, capabilities) live in app/core_rules.py and cannot be changed from here.
"""
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .config import Settings

DEFAULT_DIR = Path(__file__).parent / "personas" / "felix"


class PersonaError(RuntimeError):
    pass


@dataclass(frozen=True)
class Persona:
    name: str
    role: str
    texts: tuple  # (file name, raw text) in order

    def text(self, s: Settings) -> str:
        def num(v) -> str:
            return f"{v:,}".replace(",", ".")
        values = {"{name}": self.name, "{owner}": s.owner_name, "{email}": s.owner_email, "{base}": s.base_url,
                  "{saved}": num(s.frieda_saved_eur), "{goal}": num(s.frieda_goal_eur)}
        parts = []
        for _, raw in self.texts:
            for key, value in values.items():
                raw = raw.replace(key, value)
            parts.append(raw.strip())
        return "\n\n".join(p for p in parts if p)


def load(directory: str | Path | None = None) -> Persona:
    base = Path(directory) if directory else DEFAULT_DIR
    conf = base / "persona.toml"
    if not conf.is_file():
        raise PersonaError(f"Persona-Ordner ohne persona.toml: {base}")
    data = tomllib.loads(conf.read_text(encoding="utf-8"))
    name = str(data.get("name", "")).strip()
    if not name:
        raise PersonaError("persona.toml braucht ein Feld name.")
    files = sorted(base.glob("*.md"), key=lambda p: (p.name != "persona.md", p.name))  # persona.md first
    texts = tuple((p.name, p.read_text(encoding="utf-8")) for p in files)
    if not texts:
        raise PersonaError(f"Persona-Ordner ohne .md-Dateien: {base}")
    return Persona(name=name, role=str(data.get("role", "")).strip(), texts=texts)


def current(s: Settings) -> Persona:
    return load(s.persona_dir or None)
