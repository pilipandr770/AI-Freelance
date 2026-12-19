"""Services the persona offers. Only services listed here can be ordered.

Each entry carries everything about its service: title, description (short, deliverable), price inputs, form, and the
card for the start page ("card": icon, title, text). Adding an entry adds the service to the order form, the cards, the
persona's knowledge and llms.txt; removing it (or leaving its key out of SERVICES_ENABLED) removes all of them.
"""
from ..config import settings

SERVICES = {
    "ki-sichtbarkeit": {
        "card": ('🔎', 'SEO- und KI-Sichtbarkeits-Audit',
                 'Findet Google Ihre Website, und können ChatGPT, Claude und Perplexity sie lesen und empfehlen? Bericht mit konkreten Schritten.'),
        "partners": ["kichatpro"],
        "title": "Sieht mich die KI? SEO- und KI-Sichtbarkeits-Check",
        "short": "SEO-Check Ihrer Website plus Prüfung, ob ChatGPT, Claude, Perplexity & Co. Ihre Seite lesen dürfen und verstehen.",
        "deliverable": "Bericht (Deutsch) mit Ampel-Checkliste, Prioritäten und konkreten Korrekturen. Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.",
        "skill": "seo-audit (Anthropic, marketing plugin)",
        # inputs for the price estimate
        "est_input_tokens": 80_000,
        "est_output_tokens": 16_000,
        "est_web_searches": 5,
        "server_eur": 0.50,
        "review_minutes": 20,
        "fields": ["url", "region", "zielgruppe", "wettbewerber", "hinweise"],
    },
    "sicherheits-check": {
        "card": ('🛡️', 'Cybersicherheit: passiver Check mit Bericht',
                 'Prüfung von außen, ohne Angriff: HTTPS, Zertifikat, Sicherheits-Header, Cookies, sichtbare Versionen. Verständlicher Bericht mit Prioritäten.'),
        "title": "Sicherheits-Check von außen (passiv)",
        "short": "Wie gut ist Ihre Website von außen geschützt? Felix prüft, was jeder Browser sieht: HTTPS und Zertifikat, "
                 "Sicherheits-Header, Cookies, sichtbare Software-Versionen, fremde Skripte und den Schutz Ihrer E-Mail-Domain "
                 "vor Fälschung (SPF, DMARC). Mit Note von A bis F.",
        "deliverable": "Bericht (Deutsch) mit Note, den 3 wichtigsten Punkten und einer Anleitung zum Beheben. "
                       "Kein Penetrationstest: Felix greift nichts an und sucht keine versteckten Dateien. "
                       "Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.",
        "skill": "eigene Prüfliste nach OWASP Secure Headers",
        "est_input_tokens": 20_000,
        "est_output_tokens": 10_000,
        "est_web_searches": 0,
        "server_eur": 0.50,
        "review_minutes": 15,
        "fields": ["url", "hinweise"],
        "extra_consents": {"rechte": "Ich bin Inhaber dieser Website und Domain oder ausdrücklich berechtigt, sie prüfen zu lassen."},
    },
    "landingpage": {
        "card": ('🌐', 'Website-Visitenkarte',
                 'Moderne einseitige Website für Ihr Unternehmen, mit Impressum und Datenschutz, ohne Cookies und Tracking.'),
        "partners": ["smartshop", "kichatpro"],
        "title": "Website-Visitenkarte / Landingpage",
        "short": "Eine moderne, schnelle Website auf einer Seite für Ihr Unternehmen: Leistungen, Kontakt, Bilder, "
                 "dazu Impressum und Datenschutzerklärung. Ohne Cookies, ohne Tracking, ohne Google Fonts.",
        "deliverable": "Fertige Website als ZIP zum Hochladen bei Ihrem Hoster, mit Vorschau. Eine Änderungsrunde "
                       "ist im Preis enthalten. Lieferung in der Regel innerhalb von 3 Werktagen nach Zahlung.",
        "skill": "frontend-design (Anthropic)",
        "est_input_tokens": 40_000,
        "est_output_tokens": 40_000,
        "est_web_searches": 0,
        "server_eur": 1.00,
        "review_minutes": 60,
        "revisions": 1,
        "uploads": True,
        "form": "public/_landing_fields.html",
        "fields": ["firma", "inhaber", "vertreten", "anschrift", "kontakt_telefon", "kontakt_email", "ustid",
                   "registergericht", "registernummer", "branche", "leistungen", "zielgruppe", "oeffnungszeiten",
                   "stil", "farben", "texte", "bestehende_website", "hinweise"],
        "required": ["firma", "inhaber", "anschrift", "kontakt_email", "branche", "leistungen"],
        "extra_consents": {"rechte": "Ich habe die Rechte an den hochgeladenen Bildern und Texten.",
                           "rechtstexte": "Mir ist klar, dass ich Impressum und Datenschutzerklärung vor der "
                                          "Veröffentlichung selbst prüfen muss (keine Rechtsberatung)."},
    },
    "shop-einrichtung": {
        "card": ('🧩', 'SmartShop einrichten',
                 'Felix füllt Ihren neuen SmartShop: Texte, Kategorien, Produkte, Startseite und SEO.'),
        "partners": ["kichatpro"],
        "title": "SmartShop einrichten",
        "short": "Sie haben einen Shop auf SmartShop eröffnet, aber er ist noch leer? Felix richtet ihn ein: Texte, "
                 "Gestaltung, Kategorien, Produkte mit Beschreibungen, Startseite, SEO, den KI-Verkäufer im Shop, den "
                 "KI-Blogger mit einem Redaktionsplan und bis zu 3 Blog-Entwürfe.",
        "deliverable": "Ein Mensch prüft Felix' Plan, bevor etwas in Ihrem Shop geändert wird. Produkte werden deaktiviert "
                       "angelegt, Blogartikel als Entwurf: Sie schalten selbst frei. Bis zu 12 Kategorien und 30 Produkte. "
                       "Lieferung in der Regel innerhalb von 3 Werktagen nach Zahlung.",
        "skill": "eigene Anleitung (SmartShop-Handbuch, API v1)",
        "est_input_tokens": 48_000,
        "est_output_tokens": 18_000,
        "est_web_searches": 0,
        "server_eur": 0.50,
        "review_minutes": 45,
        "uploads": True,
        "form": "public/_shop_fields.html",
        "secret_field": "api_token",
        "fields": ["shop_url", "api_token", "firma", "branche", "sortiment", "zielgruppe", "stil", "texte", "hinweise"],
        "required": ["shop_url", "api_token", "firma", "branche", "sortiment"],
        "extra_consents": {"zugriff": "Ich erlaube Felix, meinen Shop über den API-Token einzurichten, nachdem ein Mensch "
                                      "den Plan geprüft hat. Ich widerrufe den Token nach der Lieferung.",
                           "rechte": "Ich habe die Rechte an den hochgeladenen Bildern und Texten."},
    },
    "ki-testpanel": {
        "card": ('👥', 'Marktforschung mit 200 KI-Personas',
                 'Idee, Angebot oder Landingpage testen, bevor Sie entwickeln: 200 fiktive Kundinnen und Kunden sagen, was sie verstehen, was sie stört, welche Funktionen zählen und was es kosten darf.'),
        "title": "KI-Testpanel: 200 Personas prüfen Ihr Angebot",
        "short": "Bevor Sie etwas starten: 200 fiktive KI-Personas, von der Studentin bis zum Geschäftsführer, lesen Ihre "
                 "Website oder Ihr Angebot und sagen, ob sie es verstehen, ihm vertrauen, es kaufen würden, was es kosten "
                 "darf und welche geplanten Funktionen ihnen wirklich wichtig sind.",
        "deliverable": "Bericht (Deutsch) mit Kennzahlen, Ranking Ihrer geplanten Funktionen, Preiskurve, Zielgruppen, den "
                       "häufigsten Bedenken und Empfehlungen. Synthetische Marktforschung: Hinweise und Hypothesen, kein "
                       "Ersatz für Gespräche mit echten Kund:innen. Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.",
        "skill": "eigene Anleitung (Markt-Panel aus dem Club-Projekt)",
        "est_input_tokens": 220_000,
        "est_output_tokens": 160_000,
        "est_web_searches": 0,
        "server_eur": 1.00,
        "review_minutes": 30,
        "form": "public/_panel_fields.html",
        "fields": ["url", "produkt", "angebot", "funktionen", "preis", "zielgruppe_typ", "region_typ", "hinweise"],
        "required": ["produkt", "angebot"],
        "choices": {"zielgruppe_typ": ["beide", "privat", "business"], "region_typ": ["de", "rhein-main"]},
    },
    "barrierefreiheit": {
        "card": ('♿', 'Barrierefreiheits-Check (BFSG)',
                 'Können alle Menschen Ihre Website nutzen? Prüfung nach WCAG 2.1 mit Liste der Mängel und Lösungen.'),
        "title": "Barrierefreiheits-Check (BFSG)",
        "short": "Können Menschen mit Seh-, Hör- oder motorischen Einschränkungen Ihre Website nutzen? Felix prüft bis zu "
                 "3 Seiten automatisch nach den Grundregeln der WCAG 2.1: Alternativtexte, Beschriftung von Formularen, "
                 "Kontraste, Überschriften, Tastatur-Fokus, Zoom und den Hinweis zur Barrierefreiheit. Mit Note von A bis F.",
        "deliverable": "Bericht (Deutsch) mit Note, den 3 wichtigsten Punkten, Tabelle aller Prüfungen und konkreten "
                       "Korrekturen mit Code-Beispielen. Automatische Tests finden nur einen Teil der Barrieren; keine "
                       "Rechtsberatung. Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.",
        "skill": "eigene Prüfliste nach WCAG 2.1 AA",
        "est_input_tokens": 40_000,
        "est_output_tokens": 12_000,
        "est_web_searches": 0,
        "server_eur": 0.50,
        "review_minutes": 20,
        "fields": ["url", "weitere_seiten", "hinweise"],
    },
    "dokumente": {
        "card": ('📄', 'Präsentation, Word oder Excel',
                 'Aus Stichpunkten oder Zahlen wird eine fertige Präsentation, ein Dokument oder eine Tabelle.'),
        "title": "Präsentation, Word-Dokument oder Excel-Tabelle",
        "short": "Sie liefern Stichpunkte, Texte oder Zahlen, Felix macht daraus eine fertige PowerPoint-Präsentation, "
                 "ein gegliedertes Word-Dokument (z. B. Angebot, Konzept, Handout) oder eine Excel-Tabelle mit Formeln, "
                 "auf Wunsch mit Ihrem Logo und Ihren Farben.",
        "deliverable": "Bearbeitbare Datei (.pptx, .docx oder .xlsx), auf Wunsch zusätzlich als PDF. Ein Mensch öffnet und "
                       "prüft die Datei vor der Lieferung. Eine Änderungsrunde ist im Preis enthalten. Felix erfindet keine "
                       "Zahlen: Fehlendes wird als Platzhalter markiert. Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.",
        "skill": "pptx / docx / xlsx (Anthropic, vorgefertigte Agent Skills)",
        "est_input_tokens": 600_000,  # measured 2026-12-16: an 8-slide deck read ~617k tokens in the skill container
        "est_output_tokens": 40_000,
        "est_web_searches": 0,
        "server_eur": 1.00,
        "review_minutes": 30,
        "revisions": 1,
        "uploads": True,
        "form": "public/_dokument_fields.html",
        "fields": ["dokumenttyp", "titel", "zweck", "zielgruppe", "inhalt", "umfang", "firma", "stil", "farben", "hinweise"],
        "required": ["dokumenttyp", "titel", "inhalt"],
        "choices": {"dokumenttyp": ["praesentation", "dokument", "tabelle"]},
        "extra_consents": {"rechte": "Ich habe die Rechte an den hochgeladenen Bildern, Texten und Zahlen."},
    },
    "website-waechter": {
        "card": ('👁️', 'Website-Wächter: 6 Monate',
                 'Einmal im Monat: Erreichbarkeit, Zertifikat, Sicherheit, Barrierefreiheit und Sichtbarkeit. Sie hören von Felix, wenn sich etwas verschlechtert.'),
        "title": "Website-Wächter: 6 Monate im Blick",
        "short": "Felix prüft Ihre Website einmal im Monat von außen: Erreichbarkeit, HTTPS-Zertifikat, Sicherheits-Header, "
                 "Barrierefreiheit der Startseite und ob Google und KI-Suchmaschinen Ihre Seite noch lesen dürfen. "
                 "Sie erfahren, was sich verändert hat, bevor Kunden es merken.",
        "deliverable": "Sofort ein Bericht zur Ausgangslage, danach 5 Monatsberichte (nach etwa 30, 60 … 150 Tagen) mit "
                       "Warnungen, Verschlechterungen und Verbesserungen. Einmal zahlen, kein Abo, endet automatisch. "
                       "Jeder Bericht wird von einem Menschen geprüft. Passiv: keine Angriffe, keine Garantie.",
        "skill": "eigene Prüfliste (Code, ohne KI-Text)",
        "est_input_tokens": 0,
        "est_output_tokens": 0,
        "est_web_searches": 0,
        "server_eur": 3.00,
        "review_minutes": 30,
        "fields": ["url", "hinweise"],
        "extra_consents": {"rechte": "Ich bin Inhaber dieser Website und Domain oder ausdrücklich berechtigt, sie "
                                     "6 Monate lang regelmäßig prüfen zu lassen."},
    },
}


def _only_enabled(all_services: dict) -> dict:
    wanted = [k.strip() for k in settings.services_enabled.split(",") if k.strip()]
    return {k: v for k, v in all_services.items() if k in wanted} if wanted else all_services


SERVICES = _only_enabled(SERVICES)
