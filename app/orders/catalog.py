"""Services Felix offers. Only services listed here can be ordered."""

SERVICES = {
    "ki-sichtbarkeit": {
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
}
