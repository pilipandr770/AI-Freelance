"""Sieht mich die KI? SEO- und KI-Sichtbarkeits-Check: card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'ki-sichtbarkeit',
    'instant_pay': True,  # same work every time: pay right after the form, no price check by the owner
    'order': 10,
    'card': {   'icon': '🔎',
                'title': 'SEO- und KI-Sichtbarkeits-Audit',
                'text': 'Findet Google Ihre Website, und können ChatGPT, Claude und Perplexity sie lesen und '
                        'empfehlen? Bericht mit konkreten Schritten.'},
    'partners': ['kichatpro'],
    'title': 'Sieht mich die KI? SEO- und KI-Sichtbarkeits-Check',
    'short': 'SEO-Check Ihrer Website plus Prüfung, ob ChatGPT, Claude, Perplexity & Co. Ihre Seite lesen dürfen '
             'und verstehen.',
    'deliverable': 'Bericht (Deutsch) mit Ampel-Checkliste, Prioritäten und konkreten Korrekturen. Lieferung in '
                   'der Regel innerhalb von 2 Werktagen nach Zahlung.',
    'skill': 'seo-audit (Anthropic, marketing plugin)',
    'est_input_tokens': 80000,
    'est_output_tokens': 16000,
    'est_web_searches': 5,
    'server_eur': 0.5,
    'review_minutes': 20,
    'fields': ['url', 'region', 'zielgruppe', 'wettbewerber', 'hinweise']}


def run(inputs: dict, settings: Settings):
    from .. import ki_check
    return ki_check.run(inputs, settings)
