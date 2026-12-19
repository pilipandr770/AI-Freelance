"""Barrierefreiheits-Check (BFSG): card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'barrierefreiheit',
    'instant_pay': True,  # same work every time: pay right after the form, no price check by the owner
    'order': 40,
    'card': {   'icon': '♿',
                'title': 'Barrierefreiheits-Check (BFSG)',
                'text': 'Können alle Menschen Ihre Website nutzen? Prüfung nach WCAG 2.1 mit Liste der Mängel und '
                        'Lösungen.'},
    'title': 'Barrierefreiheits-Check (BFSG)',
    'short': 'Können Menschen mit Seh-, Hör- oder motorischen Einschränkungen Ihre Website nutzen? {name} prüft bis '
             'zu 3 Seiten automatisch nach den Grundregeln der WCAG 2.1: Alternativtexte, Beschriftung von '
             'Formularen, Kontraste, Überschriften, Tastatur-Fokus, Zoom und den Hinweis zur Barrierefreiheit. Mit '
             'Note von A bis F.',
    'deliverable': 'Bericht (Deutsch) mit Note, den 3 wichtigsten Punkten, Tabelle aller Prüfungen und konkreten '
                   'Korrekturen mit Code-Beispielen. Automatische Tests finden nur einen Teil der Barrieren; keine '
                   'Rechtsberatung. Lieferung in der Regel innerhalb von 2 Werktagen nach Zahlung.',
    'skill': 'eigene Prüfliste nach WCAG 2.1 AA',
    'est_input_tokens': 40000,
    'est_output_tokens': 12000,
    'est_web_searches': 0,
    'server_eur': 0.5,
    'review_minutes': 20,
    'fields': ['url', 'weitere_seiten', 'hinweise']}


def run(inputs: dict, settings: Settings):
    from .. import a11y
    return a11y.run(inputs, settings)
