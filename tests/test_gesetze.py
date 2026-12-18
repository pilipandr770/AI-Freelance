import json
from types import SimpleNamespace

import pytest

from app.config import settings
from app.orders import gesetze, pricing
from app.orders.catalog import SERVICES
from tests.test_orders import setting

HIT = {"slug": "bgb", "law_abbreviation": "BGB", "enbez": "§ 286", "titel": "Verzug des Schuldners",
       "text": "Zeile eins\nZeile zwei", "stand": ["Stand: 2026-12-14"], "source_url": "https://www.gesetze-im-internet.de/bgb/__286.html",
       "score": 0.9, "law_title": "Bürgerliches Gesetzbuch"}


def test_pick_hits_dedupes_ranks_and_numbers():
    other = {**HIT, "enbez": "§ 288", "score": 0.7}
    low = {**HIT, "score": 0.2}
    hits = gesetze.pick_hits([[{**HIT, "slug": "bgb", "law": "BGB", "titel": "Verzug des Schuldners"}, other], [low]], limit=5)
    assert [h["id"] for h in hits] == [1, 2] and hits[0]["enbez"] == "§ 286" and hits[0]["score"] == 0.9


def test_fill_quotes_inserts_verbatim_text_and_drops_unknown_ids():
    hits = gesetze.pick_hits([[{**HIT, "law": "BGB"}]])
    out = gesetze.fill_quotes("A\n{{TEXT:1}}\nB {{TEXT:9}}", hits)
    assert "> Zeile eins\n> Zeile zwei" in out and "Stand: 2026-12-14" in out and "Stand: Stand" not in out and "{{TEXT" not in out
    assert "gesetze-im-internet.de" in out


def test_rdg_flags_detect_case_assessment():
    assert gesetze.rdg_flags("Sie haben Anspruch auf Ersatz.")
    assert gesetze.rdg_flags("In Ihrem Fall ist das klar.")
    assert not gesetze.rdg_flags("Die Vorschrift regelt allgemein den Verzug.")


def test_search_parses_and_rejects(monkeypatch):
    class R:
        def __init__(self, data): self.data = data
        def read(self): return json.dumps(self.data).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    with setting(laws_api_url="http://laws:8000"):
        monkeypatch.setattr(gesetze.urllib.request, "urlopen",
                            lambda url, timeout: R([HIT, {"text": ""}, {**HIT, "source_url": "javascript:x"}]))
        hits = gesetze.search(settings, "Verzug")
        assert len(hits) == 2 and hits[1]["source_url"] == ""
        monkeypatch.setattr(gesetze.urllib.request, "urlopen", lambda url, timeout: R({"x": 1}))
        with pytest.raises(RuntimeError):
            gesetze.search(settings, "Verzug")
    with setting(laws_api_url=""):
        with pytest.raises(RuntimeError):
            gesetze.search(settings, "Verzug")


def test_run_end_to_end_with_fakes(monkeypatch):
    msg = SimpleNamespace(content=[SimpleNamespace(type="text", text='["Verzug Zahlung", "Mahnung"]')], model="m",
                          usage=SimpleNamespace(input_tokens=10, output_tokens=5))
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: msg))
    seen = {}

    def fake_report(system, prompt, settings, **kw):
        seen["prompt"] = prompt
        return "## Fundstellen\n{{TEXT:1}}\nAllgemein: regelt den Verzug.", {"input_tokens": 100, "output_tokens": 50, "models": ["m"]}
    monkeypatch.setattr(gesetze, "write_report", fake_report)
    report, usage = gesetze.run({"sachverhalt": "Kunde zahlt nicht"}, settings, client=client,
                                searcher=lambda q: [{**HIT, "law": "BGB"}])
    assert "> Zeile eins" in report and "keine rechtsberatung" in report.lower() and not usage["rdg_flags"]
    assert usage["queries"] == ["Verzug Zahlung", "Mahnung"] and usage["input_tokens"] == 110
    assert "Kunde zahlt nicht" in seen["prompt"]
    monkeypatch.setattr(gesetze, "write_report", lambda *a, **k: ("Sie haben Anspruch. {{TEXT:1}}", {"input_tokens": 1, "output_tokens": 1}))
    flagged, usage = gesetze.run({"sachverhalt": "x"}, settings, client=client, searcher=lambda q: [{**HIT, "law": "BGB"}])
    assert flagged.startswith("> **Zur Prüfung") and usage["rdg_flags"]
    with pytest.raises(RuntimeError):
        gesetze.run({"sachverhalt": "x"}, settings, client=client, searcher=lambda q: [])


def test_service_is_in_catalog_with_fair_price_and_form(client):
    svc = SERVICES["anwalt-vorbereitung"]
    assert 1499 <= pricing.quote(svc, settings).gross_cents <= 1999
    with setting(orders_enabled=True):
        html = client.get("/auftrag?service=anwalt-vorbereitung").text
    assert 'name="sachverhalt"' in html and "consent_keine_beratung" in html and "keine Rechtsberatung" in html
