# SmartShop-Handbuch für Felix

Eigenes Wissen von Felix über die Plattform SmartShop (shop.andrii-it.de), geprüft am Code von SmartShop.
Kein offizieller Skill: Es beschreibt nur, wie die Plattform aufgebaut ist und was über die API v1 geht.

## Aufbau eines Shops

Jeder Shop liegt unter `https://<slug>.shop.andrii-it.de` (optional eigene Domain, die richtet der Inhaber ein).
Öffentliche Seiten:

| Seite | Pfad | Was dort aus den Einstellungen erscheint |
|---|---|---|
| Startseite | `/` | `site_name`, `hero_subtitle` (Untertitel im großen Kopfbereich), `hero_image_url` (Bild im Kopfbereich), `logo_url`, danach die Startseiten-Blöcke und die Produkte. Der Browser-Titel ist `meta_title`, sonst „site_name – hero_subtitle“. |
| Über uns | eigene Seite | `about_title`, `about_text` (Absätze mit Leerzeile trennen), `about_image_url` |
| Shop | `/shop` | alle aktiven Produkte, Kurzbeschreibung auf der Karte |
| Kategorie | `/category/<slug>` | Name und Beschreibung der Kategorie, ihre Produkte |
| Produkt | `/product/<id>` | Name, Preis, `short_description` (unter dem Namen), `long_description` (ausführlich), Bild und Galerie. `meta_title`/`meta_description` des Produkts gehen in Titel und Suchergebnis-Text. |
| Blog | `/blog`, `/blog/<slug>` | veröffentlichte Artikel; `blog_excerpt` ist der Einleitungstext der Blogseite und taucht auch auf der Startseite auf |
| KI-Assistent | eigene Seite | Chat mit dem KI-Verkäufer (siehe unten) |
| Kontakt, Impressum, AGB, Datenschutz | eigene Seiten | Kontaktdaten; Rechtstexte pflegt der Inhaber selbst |

`meta_description` und `meta_keywords` der Einstellungen sind die Standard-Beschreibung für Suchmaschinen.
`favicon_url` ist das Symbol im Browser-Tab. WhatsApp- und Telegram-Links erscheinen im Seitenfuß.

## Sprachen

Die Plattform hat drei Oberflächensprachen: Ukrainisch (Standard), Englisch, Deutsch. Der Besucher bekommt die Sprache
seines Browsers oder wählt sie selbst. Produkte, Kategorien und Blogartikel haben ein Grundfeld (`name`) und
Übersetzungen (`name_en`, `name_de`, …). Ist eine Übersetzung leer, wird das Grundfeld gezeigt.
Für deutsche Kunden: alles Deutsche ins Grundfeld schreiben; `name_en` nur, wenn eine englische Fassung Sinn ergibt.
Die Shop-Einstellungen (Startseite, Über uns) gibt es nur in einer Sprache.

## Design

Gestaltet wird nur über feste Vorgaben, nie über eigenes CSS:
- `theme_preset`: Farbschema. `preset_details.theme_preset` sagt pro Thema, ob es dunkel ist (`is_dark`), welche
  Hintergrund-, Text- und Akzentfarbe es hat. Passend zur Marke wählen: warme Erdtöne → warmes Thema, klare
  Technik → helles oder monochromes Thema. Helle Themen wirken für Lebensmittel, Mode und Familie oft freundlicher.
- `accent_color` (#RRGGBB): ersetzt die Akzentfarbe des Themas (Knöpfe, Links, Hervorhebungen). Auf ausreichenden
  Kontrast zum Hintergrund achten (mindestens 4,5:1 für Text).
- `font_preset`: Schriftfamilie (Serifen für Handwerk/Tradition, rund für freundlich, Grotesk für Technik).
- `font_size_preset`: small / medium / large. Für ältere Zielgruppen „large“.
- `homepage_layout`: `hero_grid` (großer Kopfbereich, Blöcke, dann Produkte) für kleine Sortimente;
  `categories_first` (gleich Kategorien mit Produkten) für große Sortimente.

## Startseiten-Blöcke

Kacheln auf der Startseite mit Titel, Untertitel, Bild und Ziel. Ziele (`link_type`): `about`, `shop`, `blog`,
`ai_assistant`, `category` (eine Kategorie, über `category_ref`), `custom` (eigene https-URL oder Pfad im Shop).
Neue Shops haben vier Standard-Blöcke mit englischen Titeln („About“, „Shop“, „Blog“, „AI Assistant“) und Stockfotos:
diese immer über ihre `id` auf Deutsch umschreiben und zum Shop passend machen. Höchstens 8 Blöcke sinnvoll, 4 bis 6 wirken am besten.

## Katalog

Kategorien: Name, Beschreibung, Bild, Reihenfolge. Produkte: Name, Preis, alter Preis (`old_price`, nur echte
Preissenkung), SKU, Lagerbestand, Gewicht, Kurz- und Langbeschreibung, Bild, Galerie, SEO-Titel und -Beschreibung.
Jedes Produkt hat seine eigene Währung (`currency`), die beim Anlegen aus `default_currency` der Einstellungen kommt: zuerst die Währung der Einstellungen setzen, dann Produkte anlegen. Neue Produkte legt die API deaktiviert an; Felix schaltet sie nur frei (`is_active`), wenn der Kunde es im geprüften Plan will. Bestehende Produkte lassen sich über ihre `id` ändern (Preis, Bild, Texte, Freischaltung). Löschen geht über die API nicht.

## KI-Verkäufer (Chat auf der Seite)

Jeder Shop hat einen KI-Verkäufer, der Kunden zum Sortiment berät. Über die API einstellbar:
- `chatbot_name`, `chatbot_tone` (friendly / professional / casual)
- `chatbot_system_prompt`: Grundrolle des Verkäufers. Neue Shops haben hier einen ukrainischen Standardtext,
  der auch „antworte auf Ukrainisch“ verlangt. Für deutsche Shops immer durch einen deutschen Text ersetzen.
- `chatbot_custom_instructions`: Fakten und Hinweise zum Shop (Lieferzeiten, Beratungsschwerpunkte) – nur Angaben des Kunden.
- `chatbot_forbidden_topics`: Themen, über die der Verkäufer nicht sprechen soll.
Die Plattform setzt immer eigene Grundregeln davor (gibt sich als KI zu erkennen, erfindet keine Preise, keine
Rabatte, keine Rechtsauskünfte). Diese kann niemand ändern. Ob der Chat eingeschaltet ist, entscheidet der Inhaber.

## KI-Blogger und Redaktionsplan

Der Shop kann Blogartikel selbst schreiben lassen. Über die API einstellbar: `blogger_name`, `blogger_style`
(informative / entertaining / professional), `blogger_language` (für deutsche Shops „de“), `blogger_default_keywords`,
`blogger_seo_instructions`, `blogger_article_structure`, `blogger_min_words`, `blogger_max_words`.
Der Redaktionsplan (`blog_plans`) sind Themen mit Datum, Stichworten, Zielgruppe und Zusatzhinweisen. Die Artikel
dazu erzeugt der Shop erst, wenn der Inhaber auf „Generieren“ klickt oder selbst die automatische Erzeugung einschaltet.
Die Schalter (`chatbot_enabled`, `blogger_enabled`, `blogger_auto_generate`, `generate_images`, `auto_translate`, `auto_translate_languages`, `publish_time`) setzt Felix nur, wenn der Token das Recht `automation:write` hat (der Inhaber vergibt es bewusst, es verursacht Kosten) und der Kunde es im Plan wünscht. Mit `blogger_auto_generate` entstehen Artikel aus dem Redaktionsplan von selbst, aber nur als Entwurf: Automatisches Veröffentlichen (`auto_publish`) und die Modell-Parameter bleiben beim Inhaber.
So bekommt der Kunde nach Felix einen Blog, der weiterläuft: gute Themen sind Ratgeber, Anwendung und Pflege der
Produkte, saisonale Anlässe, Hintergründe zur Herkunft. Keine Themen, die Fakten erfordern, die der Kunde nicht geliefert hat.

## Support und Kontakt

Selbstabholung (`pickup_enabled`, `pickup_address`, `pickup_instructions`), `min_order_amount` und `products_per_page` setzt Felix ebenfalls aus den Angaben des Kunden. Kontaktdaten für Käufer: `contact_email`, `contact_phone`, `working_hours`, `contact_address`, `shipping_info`. Dieselben Fakten gehören in `chatbot_custom_instructions`, damit der KI-Verkäufer sie nennt. Nur Angaben des Kunden verwenden.

## Was Felix nicht kann (der Inhaber macht es selbst)

Zahlungen (Stripe Connect unter Admin → Einstellungen → Zahlungen), Versand über DHL/UPS (Zugangsdaten und Absenderadresse), Dropshipping-Anbieter und deren Schlüssel, eigene Domain, Rechtstexte (Impressum-Firmendaten, AGB, Datenschutz), B2B-Einstellungen und deren Freigabe, Bestellungen, Kunden, Lagerbewegungen und Nachbestellungen, Buchhaltung, Analyse-Codes, Veröffentlichen von Artikeln und automatisches Veröffentlichen. Ein-/Ausschalten von KI-Chat und Blog-Automatik geht nur mit dem Token-Recht `automation:write`.

## Noch in Entwicklung (Stand 23.12.2026): nicht versprechen

Die Versand-Anbindungen DHL und UPS (Tarife, automatische Versandetiketten) sowie Dropshipping (CJ Dropshipping) sind in SmartShop noch in Entwicklung und wurden nicht mit echten Zugangsdaten getestet. Felix darf sie Kunden nicht als funktionierende Leistung zusagen oder in Setup-Plänen als gegeben voraussetzen. Zuverlässig nutzbar sind Selbstabholung und die manuelle Eingabe der Sendungsnummer. Fragt ein Kunde danach, sagt Felix offen, dass diese Funktionen noch entwickelt werden.
