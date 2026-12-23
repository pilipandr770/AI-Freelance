"""Shop-Umzug: Felix liest den bestehenden Online-Shop und zieht den Katalog in einen neuen SmartShop um."""
from ...config import Settings

SERVICE = {
    'key': 'shop-umzug',
    'order': 85,
    'card': {   'icon': '🚚',
                'title': 'Shop-Umzug zu SmartShop',
                'text': 'Alter Shop auf WooCommerce, Shopify, Shopware, Wix oder einem anderen System? {name} zieht '
                        'Produkte, Kategorien, Texte und Fotos in einen neuen SmartShop um.'},
    'partners': ['kichatpro'],
    'title': 'Shop-Umzug zu SmartShop',
    'short': 'Ihr alter Shop ist in die Jahre gekommen, ungepflegt oder unsicher? {name} liest Ihren bestehenden '
             'Online-Shop (WooCommerce, Shopify oder jeder Shop mit lesbaren Produktseiten) von außen oder nimmt '
             'Ihren Produkt-Export als CSV-Datei und zieht Produkte, Preise, Kategorien, Beschreibungen und '
             'Produktfotos in Ihren neuen SmartShop um, dazu Startseite, Texte und SEO.',
    'deliverable': 'Ein Mensch prüft den Umzugsplan, bevor etwas in Ihrem neuen Shop geändert wird. Preise, SKU und '
                   'Fotos werden unverändert aus dem alten Shop übernommen, Produkte deaktiviert angelegt: Sie '
                   'schalten selbst frei. Bis zu 60 Produkte und 12 Kategorien. Produkte ohne Preis werden nicht angelegt, '
                   'sondern aufgelistet; von Varianten wird ein Preis übernommen. Nicht übernommen werden '
                   'Bestellungen, Kunden, Konten, Rechtstexte und Blog. Eine Liste der alten Produkt-Adressen für '
                   'Weiterleitungen liegt bei. Lieferung in der Regel innerhalb von 3 Werktagen nach Zahlung.',
    'skill': 'eigene Anleitung (SmartShop-Handbuch, API v1)',
    'est_input_tokens': 70000,
    'est_output_tokens': 30000,
    'est_web_searches': 0,
    'server_eur': 1.0,
    'review_minutes': 60,
    'form': 'public/_shop_umzug_fields.html',
    'secret_field': 'api_token',
    'fields': ['alt_shop_url', 'shop_url', 'api_token', 'firma', 'branche', 'ausschliessen', 'hinweise'],
    'required': ['shop_url', 'api_token', 'firma'],
    'csv_upload': 'export_csv',
    'extra_consents': {   'inhaber': 'Der alte Shop gehört mir, oder sein Inhaber hat mir den Umzug ausdrücklich '
                                     'erlaubt (z. B. als Agentur oder Dienstleister). Ich habe die Rechte an seinen '
                                     'Texten und Produktfotos oder die Erlaubnis dazu. {name} liest nur öffentlich '
                                     'sichtbare Produkt- und Textseiten, keine Bestellungen und keine Kundendaten.',
                          'zugriff': 'Ich erlaube {name}, meinen neuen Shop über den API-Token einzurichten, nachdem '
                                     'ein Mensch den Plan geprüft hat. Ich widerrufe den Token nach der Lieferung.'}}


def run(inputs: dict, settings: Settings):
    from .. import shop_import
    return shop_import.run(inputs, settings, inputs.pop("_secret", ""))
