"""Sicherheits-Check von außen (passiv): card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'sicherheits-check',
    'instant_pay': True,  # same work every time: pay right after the form, no price check by the owner
    'order': 20,
    'card': {   'icon': '🛡️',
                'title': 'Cybersicherheit: passiver Check mit Bericht',
                'text': 'Prüfung von außen, ohne Angriff: HTTPS, Zertifikat, Sicherheits-Header, Cookies, '
                        'sichtbare Versionen. Verständlicher Bericht mit Prioritäten.'},
    'title': 'Sicherheits-Check von außen (passiv)',
    'short': 'Wie gut ist Ihre Website von außen geschützt? {name} prüft, was jeder Browser sieht: HTTPS und '
             'Zertifikat, Sicherheits-Header, Cookies, sichtbare Software-Versionen, fremde Skripte und den Schutz '
             'Ihrer E-Mail-Domain vor Fälschung (SPF, DMARC). Mit Note von A bis F.',
    'deliverable': 'Bericht (Deutsch) mit Note, den 3 wichtigsten Punkten und einer Anleitung zum Beheben. Kein '
                   'Penetrationstest: {name} greift nichts an und sucht keine versteckten Dateien. Eine tiefere '
                   'Analyse macht der Betreiber persönlich, nur mit Vertrag und Nachweis, dass Ihnen die Domain '
                   'gehört. Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.',
    'skill': 'eigene Prüfliste nach OWASP Secure Headers',
    'est_input_tokens': 20000,
    'est_output_tokens': 10000,
    'est_web_searches': 0,
    'server_eur': 0.5,
    'review_minutes': 15,
    'fields': ['url', 'hinweise'],
    'extra_consents': {   'rechte': 'Ich bin Inhaber dieser Website und Domain oder ausdrücklich berechtigt, sie '
                                    'prüfen zu lassen.'}}


def run(inputs: dict, settings: Settings):
    from .. import seccheck
    return seccheck.run(inputs, settings)
