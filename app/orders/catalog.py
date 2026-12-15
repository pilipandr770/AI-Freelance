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
    },
}
