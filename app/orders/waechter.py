"""Service "Website-Wächter": six monthly passive checks of one website, paid once in advance (no subscription).

Every check reuses the passive collectors of the other services (security check, accessibility check, SEO/AI
visibility facts), keeps a compact snapshot and compares it with the previous one. Report and alerts are computed by
code; no AI text, so a monthly check costs no API fees. The owner reviews each report before the client gets it.
"""
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import select, update

from ..config import Settings
from . import a11y, seccheck, sitecheck

log = logging.getLogger("felix.waechter")
CHECKS_TOTAL = 6
INTERVAL = timedelta(days=30)
CERT_WARN_DAYS = 35  # the next check is 30 days away
SLOW_SECONDS = 3.0
STATUS_ICON = {"pass": "✅", "warn": "⚠️", "fail": "❌", "info": "ℹ️"}
RANK = {"pass": 0, "info": 0, "warn": 1, "fail": 2}
KEY_BOTS = ["GPTBot", "OAI-SearchBot", "ClaudeBot", "Claude-SearchBot", "PerplexityBot", "Googlebot", "Bingbot"]


def _checks(checks: list[dict]) -> dict:
    return {c["id"]: [c["status"], c["title"]] for c in checks}


def snapshot(url: str, fetcher=None, tls_fn=seccheck.tls_info, dns_fn=seccheck.dns_info) -> dict:
    """Compact, comparable facts. Each part may fail on its own; failures are recorded, not raised."""
    f = fetcher or sitecheck.Fetcher()
    snap: dict = {"at": datetime.now(timezone.utc).isoformat(timespec="minutes"), "url": url, "errors": []}
    try:
        facts = sitecheck.collect(url, f)
        p = facts["page"]
        snap.update(reachable=facts["http_status"] < 400, http_status=facts["http_status"], final_url=facts["final_url"],
                    load_seconds=round(facts["load_seconds"], 2))
        snap["seo"] = {"title": p["title"], "meta_description": p["meta_description"], "h1_count": len(p["h1"]),
                       "lang": p["lang"], "noindex": "noindex" in (p["meta_robots"] + facts["x_robots_tag"]).lower(),
                       "bots_blocked": sorted(b for b in KEY_BOTS if not facts["robots_txt"]["bots"].get(b, True)),
                       "sitemap": facts["sitemap"]["reachable"], "llms_txt": facts["llms_txt"]["present"],
                       "word_count": p["word_count"]}
    except Exception as exc:
        snap.update(reachable=False, http_status=0)
        snap["errors"].append(f"Startseite nicht abrufbar: {type(exc).__name__}")
        return snap
    try:
        sec = seccheck.collect(url, f, tls_fn, dns_fn)
        snap["security"] = {"grade": sec["grade"], "pct": sec["score_percent"], "checks": _checks(sec["checks"])}
        tls = next((c for c in sec["checks"] if c["id"] == "tls"), None)
        if tls and "Tage" in tls["detail"]:
            snap["tls_days_left"] = int(tls["detail"].split("(")[1].split(" ")[0])
    except Exception as exc:
        snap["errors"].append(f"Sicherheits-Prüfung fehlgeschlagen: {type(exc).__name__}")
    try:
        acc = a11y.collect(url, "", f)
        snap["a11y"] = {"grade": acc["grade"], "pct": acc["score_percent"], "checks": _checks(acc["pages"][0]["checks"])}
    except Exception as exc:
        snap["errors"].append(f"Barrierefreiheits-Prüfung fehlgeschlagen: {type(exc).__name__}")
    return snap


def compare(prev: dict, cur: dict) -> tuple[list[str], list[str], list[str]]:
    """Returns (alerts, worse, better) as German sentences."""
    alerts, worse, better = [], [], []
    if not cur.get("reachable"):
        alerts.append(f"Die Website war bei der Prüfung nicht erreichbar (HTTP {cur.get('http_status') or 'keine Antwort'}).")
        return alerts, worse, better
    days = cur.get("tls_days_left")
    if days is not None and days < CERT_WARN_DAYS:
        alerts.append(f"Das HTTPS-Zertifikat läuft in {days} Tagen ab. Bitte Verlängerung prüfen.")
    seo, pseo = cur.get("seo", {}), prev.get("seo", {})
    if seo.get("noindex") and not pseo.get("noindex"):
        alerts.append("Die Startseite ist neu auf „noindex“ gesetzt: Suchmaschinen sollen sie nicht mehr anzeigen.")
    newly_blocked = sorted(set(seo.get("bots_blocked", [])) - set(pseo.get("bots_blocked", [])))
    if newly_blocked:
        alerts.append("robots.txt sperrt neu: " + ", ".join(newly_blocked) + ".")
    unblocked = sorted(set(pseo.get("bots_blocked", [])) - set(seo.get("bots_blocked", [])))
    if unblocked:
        better.append("robots.txt erlaubt jetzt wieder: " + ", ".join(unblocked) + ".")
    for key, label in (("title", "Seitentitel"), ("meta_description", "Meta-Beschreibung")):
        if pseo and seo.get(key) != pseo.get(key):
            worse.append(f"{label} geändert: „{(pseo.get(key) or '–')[:120]}“ → „{(seo.get(key) or '–')[:120]}“.")
    if pseo.get("sitemap") and not seo.get("sitemap"):
        worse.append("Die Sitemap ist nicht mehr erreichbar.")
    if prev.get("load_seconds") is not None and cur.get("load_seconds", 0) > max(SLOW_SECONDS, prev["load_seconds"] * 2):
        worse.append(f"Die Startseite lädt deutlich langsamer: {prev['load_seconds']} s → {cur['load_seconds']} s.")
    for part, label in (("security", "Sicherheit"), ("a11y", "Barrierefreiheit")):
        a, b = prev.get(part), cur.get(part)
        if not a or not b:
            continue
        if b["pct"] < a["pct"]:
            worse.append(f"{label}: Note {a['grade']} ({a['pct']} %) → {b['grade']} ({b['pct']} %).")
        elif b["pct"] > a["pct"]:
            better.append(f"{label}: Note {a['grade']} ({a['pct']} %) → {b['grade']} ({b['pct']} %).")
        for cid, (status, title) in b["checks"].items():
            old = a["checks"].get(cid, [status])[0]
            if RANK.get(status, 0) > RANK.get(old, 0):
                (alerts if status == "fail" and part == "security" else worse).append(
                    f"{label} – {title}: {STATUS_ICON.get(old, old)} → {STATUS_ICON.get(status, status)}")
            elif RANK.get(status, 0) < RANK.get(old, 0):
                better.append(f"{label} – {title}: {STATUS_ICON.get(old, old)} → {STATUS_ICON.get(status, status)}")
    return alerts, worse, better


def _overview(snap: dict) -> str:
    rows = ["| Bereich | Ergebnis |", "|---|---|",
            f"| Erreichbarkeit | {'✅ HTTP ' + str(snap.get('http_status')) if snap.get('reachable') else '❌ nicht erreichbar'}"
            f"{', ' + str(snap['load_seconds']) + ' s' if snap.get('load_seconds') is not None else ''} |"]
    if snap.get("tls_days_left") is not None:
        rows.append(f"| HTTPS-Zertifikat | noch {snap['tls_days_left']} Tage gültig |")
    for part, label in (("security", "Sicherheit (von außen)"), ("a11y", "Barrierefreiheit (Startseite)")):
        if snap.get(part):
            rows.append(f"| {label} | Note {snap[part]['grade']} ({snap[part]['pct']} %) |")
    seo = snap.get("seo")
    if seo:
        blocked = ", ".join(seo["bots_blocked"]) or "keine"
        rows.append(f"| Suchmaschinen und KI | {'❌ noindex' if seo['noindex'] else '✅ indexierbar'}; gesperrte Bots: {blocked}; "
                    f"Sitemap {'✅' if seo['sitemap'] else '❌'}; llms.txt {'✅' if seo['llms_txt'] else '–'} |")
    return "\n".join(rows)


def _open_points(snap: dict, limit: int = 8) -> list[str]:
    out = []
    for part, label in (("security", "Sicherheit"), ("a11y", "Barrierefreiheit")):
        for cid, (status, title) in (snap.get(part) or {}).get("checks", {}).items():
            if status in ("fail", "warn"):
                out.append((RANK[status], f"{STATUS_ICON[status]} {label}: {title}"))
    return [t for _, t in sorted(out, key=lambda x: -x[0])][:limit]


FOOTER = ("\n\n---\n*Automatische, passive Prüfung von außen (wie ein Browser): keine Angriffe, keine Garantie für "
          "Sicherheit, Barrierefreiheit oder Rechtskonformität. Ergebnisse per Code ermittelt, von einem Menschen "
          "geprüft. Ausführliche Erklärungen und Anleitungen bieten der Sicherheits-Check und der "
          "Barrierefreiheits-Check.*")


def baseline_report(snap: dict, total: int = CHECKS_TOTAL) -> str:
    parts = [f"# Website-Wächter: Ausgangslage\n\nGeprüft: {snap.get('final_url') or snap['url']} am {snap['at'][:10]}.\n",
             _overview(snap)]
    pts = _open_points(snap)
    if pts:
        parts.append("\n## Offene Punkte\n\n" + "\n".join(f"- {p}" for p in pts))
    if snap.get("errors"):
        parts.append("\n## Nicht prüfbar\n\n" + "\n".join(f"- {e}" for e in snap["errors"]))
    parts.append(f"\n## So geht es weiter\n\nFelix prüft Ihre Website jetzt {total - 1}-mal im Abstand von etwa 30 Tagen "
                 "und meldet, was sich verändert hat: neue Probleme, Verbesserungen, ein ablaufendes Zertifikat, "
                 "gesperrte Suchmaschinen oder eine nicht erreichbare Seite.")
    return "\n".join(parts) + FOOTER


def monthly_report(prev: dict, cur: dict, number: int, total: int) -> tuple[str, int]:
    alerts, worse, better = compare(prev, cur)
    head = f"# Website-Wächter: Prüfung {number} von {total}\n\nGeprüft: {cur.get('final_url') or cur['url']} am {cur['at'][:10]}.\n"
    parts = [head]
    if alerts:
        parts.append("## ❗ Bitte zeitnah ansehen\n\n" + "\n".join(f"- {a}" for a in alerts))
    if not (alerts or worse or better):
        parts.append("**Keine Veränderungen seit der letzten Prüfung.**")
    if worse:
        parts.append("\n## Verschlechtert oder verändert\n\n" + "\n".join(f"- {w}" for w in worse))
    if better:
        parts.append("\n## Verbessert\n\n" + "\n".join(f"- {b}" for b in better))
    parts.append("\n## Aktueller Stand\n\n" + _overview(cur))
    if cur.get("errors"):
        parts.append("\n## Nicht prüfbar\n\n" + "\n".join(f"- {e}" for e in cur["errors"]))
    if number >= total:
        parts.append("\n## Abschluss\n\nDas war die letzte vereinbarte Prüfung. Den Wächter können Sie jederzeit neu beauftragen.")
    return "\n".join(parts) + FOOTER, len(alerts)


def run(inputs: dict, settings: Settings, fetcher=None, tls_fn=seccheck.tls_info, dns_fn=seccheck.dns_info):
    """Order runner: the baseline check. The Watch row is created when the owner delivers this report."""
    snap = snapshot(inputs["url"], fetcher, tls_fn, dns_fn)
    if not snap.get("reachable"):
        raise RuntimeError("; ".join(snap["errors"]) or "Website nicht erreichbar.")
    usage = {"models": [], "skill": "eigene Prüfliste (Code, ohne KI-Text)", "input_tokens": 0, "output_tokens": 0,
             "web_searches": 0, "api_cost_usd": 0.0, "api_cost_eur": 0.0, "checked_url": snap.get("final_url")}
    return baseline_report(snap), usage, {"_watch": snap}


# ---------------------------------------------------------------- lifecycle and scheduler

def start_watch(db, order, now: datetime | None = None):
    """Called on delivery of the baseline report. Idempotent."""
    from ..models import Watch
    if db.scalar(select(Watch).where(Watch.order_id == order.id)):
        return None
    files = json.loads(order.files_json or "{}")
    now = now or datetime.now(timezone.utc)
    watch = Watch(order_id=order.id, url=json.loads(order.inputs_json)["url"], checks_total=CHECKS_TOTAL, checks_done=1,
                  active=True, next_run_at=now + INTERVAL, last_snapshot_json=json.dumps(files.get("_watch", {})))
    db.add(watch)
    db.commit()
    return watch


def run_due(session_factory, now: datetime | None = None, snapshot_fn=snapshot, notify=None, stopped=None) -> int:
    """Runs every due check once. Each watch is claimed by moving next_run_at forward first, so a crash or a second
    process never runs the same check twice. Returns the number of checks run."""
    from ..models import Order, Watch, WatchReport
    now = now or datetime.now(timezone.utc)
    done = 0
    with session_factory() as db:
        if stopped and stopped(db):
            return 0
        due = db.scalars(select(Watch).where(Watch.active.is_(True), Watch.next_run_at <= now)).all()
        for w in due:
            claimed = db.execute(update(Watch).where(Watch.id == w.id, Watch.next_run_at == w.next_run_at)
                                 .values(next_run_at=now + INTERVAL)).rowcount
            db.commit()
            if not claimed:
                continue
            db.refresh(w)
            cur = snapshot_fn(w.url)
            number = w.checks_done + 1
            md, alerts = monthly_report(json.loads(w.last_snapshot_json or "{}"), cur, number, w.checks_total)
            db.add(WatchReport(watch_id=w.id, number=number, alerts=alerts, report_md=md, snapshot_json=json.dumps(cur)))
            w.checks_done = number
            if cur.get("reachable"):  # compare the next month with the last good state
                w.last_snapshot_json = json.dumps(cur)
            if number >= w.checks_total:
                w.active = False
                w.next_run_at = None
            db.commit()
            done += 1
            order = db.get(Order, w.order_id)
            if notify:
                notify(order, number, alerts)
    return done


class Scheduler:
    """Background thread in the app process (uvicorn runs a single worker). Checks every 30 minutes."""

    def __init__(self, session_factory, notify, stopped, every_seconds: int = 1800):
        self.session_factory, self.notify, self.stopped, self.every = session_factory, notify, stopped, every_seconds
        self._stop = threading.Event()

    def _loop(self):
        while not self._stop.is_set():
            try:
                run_due(self.session_factory, notify=self.notify, stopped=self.stopped)
            except Exception:
                log.exception("watch run failed")
            self._stop.wait(self.every)

    def start(self):
        threading.Thread(target=self._loop, name="felix-waechter", daemon=True).start()

    def stop(self):
        self._stop.set()

