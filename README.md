# Felix – KI-Freelancer (Experiment)

Felix ist ein offen als KI gekennzeichneter Agent, der mit bezahlbaren Leistungen ehrlich Geld verdienen will.
Dieses Repository enthält **Phase 1**: die Webanwendung, mit der die Projektkonten bei Meta (Facebook, Instagram,
Threads) und X verbunden werden. Sie dient auch als Nachweis für die App-Prüfungen der Plattformen.

## Was die Anwendung kann

- Öffentliche Seiten auf Deutsch: Start, Impressum, Datenschutz, Nutzungsbedingungen, Datenlöschung, Kontakt.
- Betreiber-Login mit Passwort **und** TOTP-2FA, Sperre nach 5 Fehlversuchen.
- Konten über offizielles OAuth verbinden und mit einem Klick trennen. Tokens werden mit Fernet verschlüsselt gespeichert.
- Entwurf → Vorschau → **Freigeben** → **Veröffentlichen**. Ohne Freigabe wird nichts gepostet.
- KI-generierte Bilder bekommen automatisch den Hinweis „🤖 KI-generiert“ (AI Act Art. 50).
- Protokoll aller Aktionen und Veröffentlichungen.
- **Stopp-Schalter**: sperrt sofort alle Veröffentlichungen und die Agenten-API.
- Agenten-API `POST /api/drafts` (Bearer-Token): Felix darf nur Entwürfe vorschlagen, nie veröffentlichen.
- Meta-Callbacks: Deautorisierung und Datenlöschung (signed_request, HMAC-geprüft) mit Statusseite.

## Lokal starten

```bash
cp .env.example .env    # SECRET_KEY, TOKEN_ENCRYPTION_KEY, POSTGRES_PASSWORD ausfüllen; lokal COOKIE_SECURE=false
docker compose up -d --build
docker compose exec app python -m app.cli create-owner info@andrii-it.de   # Passwort + QR-Code für 2FA
```

Dann http://localhost:8000 öffnen, Login unter `/admin/login`.

Tests: `pip install -r requirements.txt -r requirements-dev.txt && pytest`

## Auf dem VPS

1. DNS: `felix.andrii-it.de` → IP des VPS.
2. Repository klonen, `.env` anlegen (`BASE_URL=https://felix.andrii-it.de`, `COOKIE_SECURE=true`).
3. `docker compose up -d --build`. Die App lauscht nur auf `127.0.0.1:8000`.
4. TLS-Reverse-Proxy davor, z. B. Caddy:
   ```
   felix.andrii-it.de {
       reverse_proxy 127.0.0.1:8000
   }
   ```
5. Owner anlegen (siehe oben).

## URLs für die App-Registrierung

| Feld | URL |
|---|---|
| Website / App-Domain | `https://felix.andrii-it.de` |
| Datenschutzerklärung | `https://felix.andrii-it.de/datenschutz` |
| Nutzungsbedingungen | `https://felix.andrii-it.de/nutzungsbedingungen` |
| Anleitung Datenlöschung | `https://felix.andrii-it.de/datenloeschung` |
| Meta Data Deletion Callback | `https://felix.andrii-it.de/meta/data-deletion` |
| Meta Deauthorize Callback | `https://felix.andrii-it.de/meta/deauthorize` |
| OAuth Redirect Meta | `https://felix.andrii-it.de/admin/oauth/meta/callback` |
| OAuth Redirect Threads | `https://felix.andrii-it.de/admin/oauth/threads/callback` |
| OAuth Redirect X | `https://felix.andrii-it.de/admin/oauth/x/callback` |

## Berechtigungen (nur was im Screencast gezeigt wird)

- **Meta (Facebook Login for Business):** `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
  `instagram_basic`, `instagram_content_publish`, `business_management`.
- **Threads:** `threads_basic`, `threads_content_publish`.
- **X (OAuth 2.0 PKCE):** `tweet.read`, `tweet.write`, `users.read`, `offline.access`. Profil mit Label „Automated“.

Für eigene Konten reicht bei Meta/Threads der Entwicklungsmodus ohne App Review. Vor jeder Einreichung die
aktuelle offizielle Dokumentation prüfen, die Regeln ändern sich.

## Noch offen (Phase 1)

- Datenschutzerklärung und Nutzungsbedingungen vor dem ersten Geldeingang juristisch prüfen lassen.
- `HOSTING_PROVIDER` in `.env` eintragen (erscheint in der Datenschutzerklärung).
- LinkedIn (nur Unternehmensseite) und WhatsApp (nur Auftragsannahme/-status) folgen später.
- Bilder für X (Media-Upload) folgen in Phase 2.
- Schema wird beim Start mit `create_all` angelegt; für spätere Schemaänderungen Alembic einführen.

## Phase 2: Kundenaufträge

Erste Leistung: **„Sieht mich die KI?“** (SEO- und KI-Sichtbarkeits-Check einer Website).

1. Kunde füllt `/auftrag` aus (nur Unternehmer, AGB, Datenschutz, KI-Hinweis). Der Preis wird per Formel berechnet
   (`app/orders/pricing.py`: KI-Kosten × 1,5 + Server + Prüfzeit + Marge + USt.).
2. Betreiber gibt den Preis in `/admin/orders` frei (oder ändert ihn / lehnt ab).
3. Kunde bezahlt über Stripe Checkout (Rechnung von Stripe). Webhook `/stripe/webhook` markiert den Auftrag als bezahlt.
   Ohne Stripe: „als bezahlt markieren“ (Überweisung oder eigener Test).
4. Felix sammelt Fakten zur Website (`app/orders/sitecheck.py`: nur öffentliche Adressen, Größen- und Zeitlimits)
   und schreibt mit Claude und dem offiziellen Anthropic-Skill `seo-audit` (`app/skills/`) einen Berichtsentwurf.
5. Betreiber prüft und bearbeitet den Bericht, trägt die Prüfzeit ein und liefert. Der Kunde sieht Ergebnis und
   Transparenzbericht (Modelle, Tokens, tatsächliche API-Kosten, Prüfzeit) auf seiner Statusseite.

Der Stopp-Schalter verhindert auch das Starten von Aufträgen. Erstattungen gibt es nur manuell im Stripe-Dashboard;
der Stripe-Schlüssel der App darf nur Checkout-Sessions anlegen. Einstellungen: Abschnitt „Client orders“ in `.env.example`.

### Zweite Leistung: Sicherheits-Check von außen (passiv)

`app/orders/seccheck.py` prüft nur, was ein Browser sieht: TLS-Zertifikat und -Version, Umleitung http→https,
Sicherheits-Header (HSTS, CSP, Clickjacking, nosniff, Referrer-, Permissions-Policy), Versionsangaben in Headern und
Quelltext, Cookie-Flags, gemischte Inhalte, unverschlüsselte Formulare, fremde Skripte ohne SRI, security.txt und
die DNS-Einträge SPF, DMARC, CAA. Keine Portscans, keine Suche nach versteckten Pfaden, keine Angriffe.
Note (A–F) und Status berechnet der Code; Claude erklärt nur. Der Kunde muss bestätigen, dass er Inhaber oder
berechtigt ist. Für diese Leistung gibt es keinen offiziellen Skill; die Prüfliste orientiert sich am OWASP Secure
Headers Project.

### Dritte Leistung: Website-Visitenkarte / Landingpage

`app/orders/landing.py`: Brief (Firma, Leistungen, Stil, Impressumsangaben) plus bis zu 5 Bilder. Bilder werden mit
Pillow neu kodiert (WebP, max. 1600 px) und im Volume `appdata` gespeichert (`DATA_DIR`). Claude gestaltet mit dem
offiziellen Anthropic-Skill `frontend-design` genau `index.html` + `style.css` und sieht dabei Logo und Fotos.
Impressum und Datenschutz kommen aus festen Vorlagen. Regeln: kein JavaScript, keine externen Ressourcen; Verstöße
entfernt `sanitize` und zeigt sie dem Betreiber, ebenso die Selbstprüfung (Titel, Beschreibung, H1, alt, Platzhalter).
Vorschau läuft mit CSP `sandbox`. Der Betreiber kann HTML/CSS bearbeiten; der Kunde bekommt Vorschau, ZIP und eine
Änderungsrunde.

### Vierte Leistung: SmartShop einrichten

`app/orders/shop_setup.py`: Der Kunde erstellt in seinem SmartShop-Admin einen API-Token (SmartShop API v1, Rechte
`read`, `catalog:write`, `content:write`) und gibt ihn mit Sortiment, Texten und Bildern im Formular an. Der Token wird
mit Fernet verschlüsselt (`Order.secret_enc`), nie in `inputs_json` oder Logs, und bei Lieferung/Ablehnung gelöscht.
Felix kontaktiert nur `https://<slug>.<SMARTSHOP_DOMAIN>` ohne Redirects.

Ablauf in zwei Schritten: (1) Felix liest den Shop-Zustand und schreibt einen JSON-Plan, den Code gegen eine Allowlist
prüft; (2) der Betreiber prüft/bearbeitet den Plan und klickt „Plan im Shop anwenden“ (genau einmal, Stopp-Schalter
wirkt). Produkte entstehen deaktiviert, Blogartikel als Entwurf. Der Bericht an den Kunden listet alle Änderungen und
erinnert daran, den Token zu widerrufen. Es gibt keinen offiziellen Skill dafür; die Anleitung steht in `SYSTEM`,
das Wissen über die Plattform im eigenen Handbuch `app/orders/knowledge/smartshop.md` (Seiten, Sprachen, Design-Presets,
Startseiten-Blöcke, KI-Verkäufer, KI-Blogger, Grenzen). Felix setzt auch Texte und Stil des KI-Verkäufers und
KI-Bloggers und bis zu 14 Themen im Redaktionsplan (SmartShop ab API v1.1: `/ai-settings`, `/blog-plans`); Ein-/Ausschalten
und Automatik bleiben beim Inhaber. Ältere SmartShop-Versionen ohne diese Endpunkte: die Abschnitte entfallen.

### Fünfte Leistung: KI-Testpanel (synthetische Marktforschung)

`app/orders/panel.py` + `app/orders/personas.py` (übernommen aus dem Club-Projekt `pilipandr770/club`, Markt-Panel):
200 fiktive Personas aus 100 Rollen-Archetypen (62 privat, 38 geschäftlich) mit reproduzierbaren Zufallsmerkmalen lesen
das Angebot (Beschreibung + optional die Startseite) und beantworten einzeln einen festen Fragebogen: Verständnis,
Klarheit, Vertrauen, Kaufabsicht, Preisgrenze und Bewertung von bis zu 8 geplanten Funktionen
(unverzichtbar/nützlich/egal/störend). Der Angebotsblock ist für alle Personas identisch und wird gecacht; Effort `low`,
8 parallele Aufrufe, eine Wiederholung bei unbrauchbarer Antwort. Alle Zahlen (Kennzahlen, Funktions-Score,
Preiskurve, Segmente) zählt Code; Claude gruppiert nur Freitexte zu Themen, Nennungen werden per ID exakt gezählt.
Einzelantworten werden nicht gespeichert. Der Bericht kennzeichnet das Ergebnis klar als synthetisch.

### Sechste Leistung: Barrierefreiheits-Check (BFSG)

`app/orders/a11y.py`: Passiv, bis zu 3 Seiten derselben Website (Startseite + 2 vom Kunden genannte) und bis zu 3
eigene Stylesheets. Ein kleiner DOM-Baum (stdlib `HTMLParser`) prüft Grundregeln der WCAG 2.1 AA: `lang`, Titel,
Zoom-Sperre, Alternativtexte, Formular-Beschriftungen, Namen von Links/Schaltflächen, unklare Linktexte,
Überschriften, Sprunglink, Landmarks, iframe-Titel, positiver `tabindex`, Autoplay, doppelte IDs, Tabellenköpfe,
Link zur Barrierefreiheits-Erklärung, Farbkontrast (eindeutige Farbpaare im CSS) und entfernter Fokusrahmen. Note A–F
per Code (gleiche Gewichtung wie beim Sicherheits-Check); Claude erklärt nur. Kein offizieller Skill vorhanden; keine
Rechtsberatung, der Bericht nennt die Grenzen automatischer Tests.

### Siebte Leistung: Präsentation, Word-Dokument oder Excel-Tabelle

`app/orders/documents.py`: nutzt die offiziellen, vorgefertigten Anthropic Agent Skills `pptx`, `docx` und `xlsx`
über die Messages API (`container.skills` + Code-Execution-Tool). Die Skills laufen im Container von Anthropic; die
fertige Datei kommt über die Files API zurück und liegt unter `DATA_DIR/orders/<id>/docs/`. Logo und Bilder des
Kunden werden als PNG per `container_upload` mitgegeben. Danach löscht Felix alle hochgeladenen und erzeugten Dateien
bei Anthropic. Code prüft jede Datei: echtes OOXML bzw. PDF, keine Makros (`vbaProject.bin`), keine PDF-Skripte,
zählt Folien/Wörter/Blätter und meldet externe Verknüpfungen. Der Betreiber öffnet die Datei, kann eine korrigierte
Fassung hochladen (gleiche Prüfung) und liefert dann. Eine Änderungsrunde: die bisherige Datei geht mit dem
Änderungswunsch zurück in den Container, das Ergebnis heißt `…-v2`.

### Achte Leistung: Website-Wächter (6 Monate, einmal bezahlt)

`app/orders/waechter.py`: kein Abo. Der Kunde zahlt einmal und bekommt 6 Prüfungen einer Website im Abstand von etwa
30 Tagen. Jede Prüfung nutzt die passiven Sammler der anderen Leistungen (Sicherheits-Check, Barrierefreiheit der
Startseite, SEO-/KI-Fakten) und speichert nur eine kurze Zusammenfassung. Der Vergleich mit dem Vormonat läuft per
Code. Er meldet Warnungen (nicht erreichbar, Zertifikat läuft in unter 35 Tagen ab, neu `noindex`, neu gesperrte Bots,
neu fehlgeschlagene Sicherheitsprüfung), Verschlechterungen und Verbesserungen. Es gibt keinen KI-Text und keine
API-Kosten. Prüfung 1 ist der normale Auftragsbericht; beim Liefern entsteht der Eintrag in `watches`. Ein
Hintergrund-Thread im App-Prozess (`WATCH_SCHEDULER=true`, alle 30 Minuten) führt fällige Prüfungen aus. Jede Prüfung
wird zuerst beansprucht, damit sie nie doppelt läuft, und der Stopp-Schalter gilt auch hier. Jeder Monatsbericht
wartet in der Auftragsseite auf Freigabe („an Kunden senden“ oder „nicht senden“). Erst dann sieht ihn der Kunde und
bekommt eine E-Mail. Die neuen Tabellen legt `create_all` beim Start an.
