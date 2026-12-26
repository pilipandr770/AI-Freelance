"""The blogger constructor: persona from a folder, rules in code, services as modules that can be switched off."""
from dataclasses import replace

from app import knowledge, offers
from app.config import settings
from app.inbox import replier
from app.orders import catalog
from app.persona import current, parse
from tests.test_horoskop import setting

LISA = """---
name: Lisa
name_ru: Лиза
gender: f
operator_de: mein Team
tagline: Lisa ist eine KI-Konditorin.
---
Ich bin Lisa, eine KI, und backe digitale Torten. Betrieben von {owner}, Website {base}. Mein Ziel: eine eigene
Backstube. Gespart: {saved} € von {goal} €.
"""


def lisa(tmp_path):
    d = tmp_path / "lisa"
    d.mkdir()
    (d / "persona.md").write_text(LISA, encoding="utf-8")
    return str(d)


def test_felix_persona_comes_from_the_file():
    p = current(settings)
    assert p.name == "Felix" and p.name_in("ru") == "Феликс" and not p.female
    text = p.role_text(settings)
    assert "Frieda" in text and "Sprüche 31" in text and settings.owner_name in text and "{owner}" not in text


def test_header_parsing_and_defaults():
    p = parse(LISA)
    assert p.name == "Lisa" and p.female and p.operator("de") == "mein Team" and p.operator("en") == "my operator"
    assert p.name_in("uk") == "Lisa" and p.tagline == "Lisa ist eine KI-Konditorin."


def test_other_persona_keeps_ai_act_safety_and_capabilities(tmp_path):
    with setting(persona_dir=lisa(tmp_path)):
        f = replier.facts(settings)
        assert "Ich bin Lisa" in f and "Backstube" in f and "Frieda" not in f
        assert "Art. 50" in f and "„Lisa ist eine KI“" in f  # AI Act from code, with the persona's name
        assert "nie als Mensch aus" in f and "Penetrationstests" in f and "Daten anderer Kunden" in f
        assert "Nutzungsrichtlinien von Anthropic" in replier.SYSTEM and "TelefonSeelsorge" in replier.SYSTEM


def test_every_service_file_describes_itself():
    for key, svc in catalog.SERVICES.items():
        assert svc["key"] == key and svc["title"] and svc["short"] and svc["deliverable"] and callable(svc["run"])
        assert "{name}" not in svc["short"] and "{name}" not in svc["deliverable"]
    for o in offers.installed():
        assert o["how"] and o["path"].startswith("/") and o["stripe_meta"] and "{name}" not in o["how"]


def test_switched_off_services_disappear_everywhere():
    off = replace(settings, services_off=("dokumente", "horoskop", "sponsor", "songs"))
    assert "dokumente" not in catalog.load(off) and "ki-sichtbarkeit" in catalog.load(off)
    assert [o["key"] for o in offers.installed(off)] == ["gesetze"]
    text = knowledge.services_text(off)
    assert "/horoskop" not in text and "service=dokumente" not in text and "/gesetze" in text


def test_service_texts_use_the_persona_name(tmp_path):
    with setting(persona_dir=lisa(tmp_path)):
        svcs = catalog.load(settings)
        assert "Lisa prüft" in svcs["sicherheits-check"]["short"]
        assert any("Lisa" in o["how"] for o in offers.installed(settings))


def test_switched_off_offer_has_no_card_or_payment_route(client):
    from app import cards
    with setting(services_off=("horoskop",)):
        assert all(c["key"] != "horoskop" for c in cards.own_cards())
        assert offers.stripe_handler({"horoskop_id": "1"}) is None
    assert offers.stripe_handler({"gesetze_id": "1"}) is not None
