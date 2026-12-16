import json
import re
from types import SimpleNamespace

import pytest

from app.config import settings
from app.main import app
from app.orders import panel, personas
from tests.test_orders import csrf, last_order

PATH = "/auftrag?service=ki-testpanel"
INPUTS = {"_order_id": 3, "produkt": "Gemüsekiste Abo", "angebot": "Bio-Gemüse jede Woche an die Tür.",
          "funktionen": "Lieferung am selben Tag\n- App mit Rezepten\nAbo pausieren", "preis": "29 € pro Monat",
          "zielgruppe_typ": "beide", "region_typ": "de"}


class FakeClient:
    """Answers like a persona: price-sensitive personas buy less and pay less."""

    def __init__(self, broken_every=0):
        self.calls = 0
        self.systems = set()
        self.broken_every = broken_every
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls += 1
        self.systems.add(kw["system"][0]["text"])
        assert kw["output_config"] == {"effort": "low"} and kw["system"][0]["cache_control"]
        user = kw["messages"][0]["content"]
        sens = int(re.search(r"Preisbewusstsein: (\d)/5", user).group(1))
        if self.broken_every and self.calls % self.broken_every == 0:
            text = "kein json"
        else:
            buy = sens <= 2
            text = json.dumps({
                "verstanden": "Gemüse im Abo", "erster_eindruck": 7, "klarheit": 6, "vertrauen": 5 + (sens <= 2),
                "relevanz": 8 if buy else 4, "kaufabsicht": "nach_test" if buy else "nein",
                "kaufwahrscheinlichkeit": 60 if buy else 10, "max_preis": "35,50 €" if buy else 15,
                "funktionen": {"1": "unverzichtbar" if buy else "egal", "2": "stoerend", "3": "nützlich", "9": "unverzichtbar"},
                "hauptgrund": "Spart Zeit" if buy else "Zu teuer", "hauptbedenken": "Preis zu hoch",
                "fehlt": "Probebox", "aenderungswunsch": "günstigere Box"})
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
                               model="claude-opus-5-5",
                               usage=SimpleNamespace(input_tokens=600, output_tokens=300, cache_read_input_tokens=2000,
                                                     cache_creation_input_tokens=0))


def fake_synth(system, prompt, settings_, **kw):
    data = json.loads(prompt)
    assert len(data["aussagen_bedenken"]) > 10
    out = {"zusammenfassung": "Viele zögern wegen des Preises.",
           "bedenken": [{"thema": "Preis", "ids": [1, 2, 3, 3, 999]}], "fehlt": [{"thema": "Probebox", "ids": [1, 2]}],
           "aenderungen": [], "empfehlungen": [{"titel": "Probebox anbieten", "warum": "Senkt Hürde.", "so_gehts": "9,90 €."}],
           "zielgruppen_fazit": "Preisbewusste springen ab.", "preis_fazit": "Unter 30 € besser.", "verzerrung_hinweis": "Zustimmung."}
    return "```json\n" + json.dumps(out) + "\n```", {"models": ["claude-opus-5-5"], "input_tokens": 5000,
                                                     "output_tokens": 2000, "api_cost_usd": 0.06}


def test_personas_sample_is_reproducible_and_varied():
    a = personas.sample(200, "beide", "de", 42)
    b = personas.sample(200, "beide", "de", 42)
    assert [p.sheet() for p in a] == [p.sheet() for p in b]
    assert len({p.label for p in a}) == 100  # every archetype appears
    assert {p.kind for p in personas.sample(50, "business", "de", 1)} == {"b"}


def test_parse_answers_rejects_garbage():
    assert panel.parse_answers("nope", 2) is None
    assert panel.parse_answers('{"kaufabsicht": "vielleicht"}', 2) is None
    a = panel.parse_answers('{"kaufabsicht": "nein", "kaufwahrscheinlichkeit": "150", "max_preis": "1.299,50 €", '
                            '"funktionen": {"1": "Störend", "2": "super", "7": "egal"}}', 2)
    assert a["kaufwahrscheinlichkeit"] == 100 and a["max_preis"] == 1299.5 and a["funktionen"] == {1: "stoerend"}


def test_run_aggregates_by_code(monkeypatch):
    monkeypatch.setattr(panel, "write_report", fake_synth)
    client = FakeClient(broken_every=10)
    md, usage = panel.run(INPUTS, settings, client=client, n=60)
    assert len(client.systems) == 1  # identical, cacheable offer block for every persona
    assert usage["personas"] == usage["personas_valid"] == 60 and client.calls > 60  # broken answers are retried once
    assert usage["api_cost_usd"] > 0.06 and usage["models"] == ["claude-opus-5-5"]
    assert "Synthetische Marktforschung" in md and "Gemüsekiste Abo" in md
    # features ranked by code: "same day" (must-have for buyers) above "app" (störend)
    assert md.index("Lieferung am selben Tag") < md.index("App mit Rezepten")
    assert "**Preis** (3×)" in md  # duplicate and out-of-range ids are not counted
    assert "Probebox anbieten" in md and "## Zielgruppen" in md and "## Preis" in md


def test_run_fails_when_too_few_answers(monkeypatch):
    monkeypatch.setattr(panel, "write_report", fake_synth)
    with pytest.raises(RuntimeError):
        panel.run(INPUTS, settings, client=FakeClient(broken_every=1), n=20)


def test_offer_includes_website_text():
    class F:
        def get(self, url):
            return {"url": url, "text": "<html><title>Kiste</title><h1>Frisch</h1><p>Jede Woche Gemüse</p></html>"}
    offer, meta = panel.offer_text({**INPUTS, "url": "https://kiste.example"}, fetcher=F())
    assert "Jede Woche Gemüse" in offer and meta["title"] == "Kiste"


def test_order_form_without_url_and_choice_validation(logged_in):
    form = {"service": "ki-testpanel", "produkt": "Kiste", "angebot": "Gemüse", "zielgruppe_typ": "privat",
            "region_typ": "de", "name": "Erika", "email": "erika@beispiel.de", "consent_agb": "1",
            "consent_datenschutz": "1", "consent_ki": "1", "consent_unternehmer": "1"}
    r = logged_in.post("/auftrag", data={**form, "zielgruppe_typ": "alle", "csrf": csrf(logged_in, PATH)})
    assert r.status_code == 200 and last_order() is None
    r = logged_in.post("/auftrag", data={**form, "csrf": csrf(logged_in, PATH)})
    assert r.status_code == 303
    inputs = json.loads(last_order().inputs_json)
    assert "url" not in inputs and inputs["zielgruppe_typ"] == "privat"
    assert "200 Personas" in logged_in.get("/auftrag").text
