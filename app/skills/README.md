# Official skills used by Felix

Felix only works with official skills published by Anthropic (and Cloudflare for the code audit).
Each folder is an unmodified copy with its licence.

| Folder | Source | Licence |
|---|---|---|
| `seo-audit/` | Anthropic `knowledge-work-plugins`, plugin `marketing` v1.2.0, skill `seo-audit` | Apache-2.0 |
| `frontend-design/` | Anthropic plugin `frontend-design` v1.1.1, skill `frontend-design` | Apache-2.0 |

`seo-audit` is the method for the "Sieht mich die KI?" check (`app/orders/ki_check.py`), `frontend-design` for landing pages (`app/orders/landing.py`).
