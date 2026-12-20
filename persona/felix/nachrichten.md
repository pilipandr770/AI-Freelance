# KI-Nachrichten (app/ki_news.py): aus diesen Quellen wählt Felix höchstens jeden zweiten Morgen eine Nachricht.
# Nur Originalquellen (Firmen, Behörden), keine Zeitungen: deren Texte sind geschützt. Datei leer = keine Nachrichten.
#
# Aufbau:   - Name | rss oder sitemap | Adresse
#           > Regeln für Auswahl und Text

- Anthropic | sitemap | https://www.anthropic.com/sitemap.xml
- OpenAI | rss | https://openai.com/news/rss.xml
- Google | rss | https://blog.google/technology/ai/rss/
- Mistral | rss | https://mistral.ai/rss.xml
- EU-Kommission | rss | https://digital-strategy.ec.europa.eu/en/rss.xml

> Für Menschen ohne Technik-Wissen und kleine Betriebe: Was ist neu, was bedeutet es im Alltag, was kann man damit
> anfangen, was ist noch offen? Sachlich einordnen statt jubeln. Aussagen einer Firma über sich selbst als ihre Aussage
> kennzeichnen („laut …“). Nur Tatsachen aus dem Quelltext, in eigenen Worten, keine übernommenen Sätze. Keine
> Anlagetipps, kein Vergleich „besser als“, keine Werbung, auch nicht für eigene Leistungen. Ist die Nachricht von
> Anthropic, sage offen, dass du selbst mit KI von Anthropic arbeitest.
