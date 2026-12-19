"""Präsentation, Word-Dokument oder Excel-Tabelle: card, description for customers and the bot, price inputs and form; run() does the work."""
from ...config import Settings

SERVICE = {
    'key': 'dokumente',
    'order': 70,
    'card': {   'icon': '📄',
                'title': 'Präsentation, Word oder Excel',
                'text': 'Aus Stichpunkten oder Zahlen wird eine fertige Präsentation, ein Dokument oder eine '
                        'Tabelle.'},
    'title': 'Präsentation, Word-Dokument oder Excel-Tabelle',
    'short': 'Sie liefern Stichpunkte, Texte oder Zahlen, {name} macht daraus eine fertige PowerPoint-Präsentation, '
             'ein gegliedertes Word-Dokument (z. B. Angebot, Konzept, Handout) oder eine Excel-Tabelle mit '
             'Formeln, auf Wunsch mit Ihrem Logo und Ihren Farben.',
    'deliverable': 'Bearbeitbare Datei (.pptx, .docx oder .xlsx), auf Wunsch zusätzlich als PDF. Ein Mensch öffnet '
                   'und prüft die Datei vor der Lieferung. Eine Änderungsrunde ist im Preis enthalten. {name} '
                   'erfindet keine Zahlen: Fehlendes wird als Platzhalter markiert. Lieferung in der Regel '
                   'innerhalb von 2 Werktagen nach Zahlung.',
    'skill': 'pptx / docx / xlsx (Anthropic, vorgefertigte Agent Skills)',
    'est_input_tokens': 600000,
    'est_output_tokens': 40000,
    'est_web_searches': 0,
    'server_eur': 1.0,
    'review_minutes': 30,
    'revisions': 1,
    'uploads': True,
    'form': 'public/_dokument_fields.html',
    'fields': [   'dokumenttyp',
                  'titel',
                  'zweck',
                  'zielgruppe',
                  'inhalt',
                  'umfang',
                  'firma',
                  'stil',
                  'farben',
                  'hinweise'],
    'required': ['dokumenttyp', 'titel', 'inhalt'],
    'choices': {'dokumenttyp': ['praesentation', 'dokument', 'tabelle']},
    'extra_consents': {'rechte': 'Ich habe die Rechte an den hochgeladenen Bildern, Texten und Zahlen.'}}


def run(inputs: dict, settings: Settings):
    from .. import documents
    return documents.run(inputs, settings)
