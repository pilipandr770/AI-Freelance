# Eine neue KI-Persona bauen (Konstruktor)

Drei Schichten, jede an ihrem Ort:

| Schicht | Wo | Ändert sich pro Persona? |
|---|---|---|
| **Fester Kern**: KI-Kennzeichnung (AI Act Art. 50), Sicherheitsregeln, Krisenregel, was das System kann und nicht kann, Antwortformat | `app/core_rules.py` (Code) | Nein. Eine Persona kann ihn nicht lockern: Ihr Text steht *unter* den Regeln, und die Regeln sagen, dass sie gewinnen. |
| **Persona**: wer spricht (Name, Rolle, Stimme, Geschichte, Ziel, Entwickler) | Ordner `app/personas/<name>/` oder ein anderer Ordner über `PERSONA_DIR` | Ja, nur Dateien. |
| **Leistungen**: jede bringt ihre eigene Beschreibung und Karte mit | `app/orders/catalog.py` (Eintrag mit `short`, `deliverable`, `card`) und `app/<paket>/offer.py` | Ja, an- und abschaltbar. |

## Persona-Ordner

```
meine-persona/
  persona.toml   # name = "Lisa", role = "KI-Konditorin"   (name ist Pflicht)
  persona.md     # wer sie ist, Stimme, Humor
  story.md       # Geschichte und Ziel
  owner.md       # wer sie gebaut hat und betreibt, was über ihn gesagt werden darf
```

Alle `*.md` im Ordner werden verwendet (`persona.md` zuerst, dann nach Dateiname). Platzhalter: `{name}`, `{owner}`,
`{email}`, `{base}`, `{saved}`, `{goal}`. Start mit `PERSONA_DIR=/pfad/zu/meine-persona` (zum Beispiel als Volume
einhängen). Ohne `PERSONA_DIR` gilt die mitgelieferte Felix-Persona.

## Leistungen an- und abschalten

- Bestellkatalog: `SERVICES_ENABLED=sicherheits-check,dokumente` zeigt nur diese Leistungen (Formular, Karten, Wissen
  der Persona, llms.txt). Leer = alle.
- Zusatzangebote (eigenes Paket `app/<name>/offer.py` mit `OFFER`): `OFFERS_ENABLED=horoskop,gesetze`. Der Verkaufsschalter
  des Angebots (`HOROSKOP_ENABLED`, `GESETZE_ENABLED`) bleibt getrennt.
- Eine neue Leistung hinzufügen: Katalogeintrag mit `short`, `deliverable`, `card` und einem Runner in
  `orders/routes.py`; oder ein Paket mit `offer.py`. Die Beschreibung für die Persona und die Karte kommen automatisch.

## Was noch Felix-spezifisch ist (nächste Schritte)

Website-Vorlagen, Impressum, Datenschutz, AGB und Bedingungen sind noch auf Felix und seine Leistungen geschrieben und
müssen für eine Auftrags-Persona aus Vorlagen erzeugt und von einer Juristin oder einem Juristen geprüft werden.
Konten und Schlüssel (Meta, X, LinkedIn, Stripe, Claude) kommen pro Persona in eine eigene `.env`.
