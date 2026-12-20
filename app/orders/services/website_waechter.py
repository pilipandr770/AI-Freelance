"""Website-Wächter: 6 Monate im Blick: card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'website-waechter',
    'instant_pay': True,  # same work every time: pay right after the form, no price check by the owner
    'service_days': 182,  # runs for 6 months: period on the invoice
    'order': 50,
    'card': {   'icon': '👁️',
                'title': 'Website-Wächter: 6 Monate',
                'text': 'Einmal im Monat: Erreichbarkeit, Zertifikat, Sicherheit, Barrierefreiheit und '
                        'Sichtbarkeit. Sie hören von {name}, wenn sich etwas verschlechtert.'},
    'title': 'Website-Wächter: 6 Monate im Blick',
    'short': '{name} prüft Ihre Website einmal im Monat von außen: Erreichbarkeit, HTTPS-Zertifikat, '
             'Sicherheits-Header, Barrierefreiheit der Startseite und ob Google und KI-Suchmaschinen Ihre Seite '
             'noch lesen dürfen. Sie erfahren, was sich verändert hat, bevor Kunden es merken.',
    'deliverable': 'Sofort ein Bericht zur Ausgangslage, danach 5 Monatsberichte (nach etwa 30, 60 … 150 Tagen) '
                   'mit Warnungen, Verschlechterungen und Verbesserungen. Einmal zahlen, kein Abo, endet '
                   'automatisch. Jeder Bericht wird von einem Menschen geprüft. Passiv: keine Angriffe, keine '
                   'Garantie.',
    'skill': 'eigene Prüfliste (Code, ohne KI-Text)',
    'est_input_tokens': 0,
    'est_output_tokens': 0,
    'est_web_searches': 0,
    'server_eur': 3.0,
    'review_minutes': 30,
    'fields': ['url', 'hinweise'],
    'extra_consents': {   'rechte': 'Ich bin Inhaber dieser Website und Domain oder ausdrücklich berechtigt, sie 6 '
                                    'Monate lang regelmäßig prüfen zu lassen.'}}


def run(inputs: dict, settings: Settings):
    from .. import waechter
    return waechter.run(inputs, settings)
