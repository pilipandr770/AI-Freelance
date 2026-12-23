"""Early warnings for the owner: e-mail alerts (once per day and topic) and the freshness of the database backup.

The backup itself is made by the `backup` service in docker-compose.yml (pg_dump every night into the `dbbackups`
volume, mounted read-only into the app at BACKUP_DIR). Here the app only looks whether the newest dump is recent, and
says so by e-mail when it is not. Nothing in this module may break the work it watches: errors are logged and swallowed.
"""
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings, settings as default_settings
from .db import SessionLocal
from .models import Setting

log = logging.getLogger("felix.monitor")
BACKUP_MAX_AGE_HOURS = 36
_last_check = 0.0


def alert_once(key: str, subject: str, body: str, s: Settings | None = None) -> bool:
    """E-mail the owner, at most once per UTC day for this key. Returns True if a mail was sent."""
    s = s or default_settings
    row_key = f"alert.{key}"[:64]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    try:
        with SessionLocal() as db:
            row = db.get(Setting, row_key)
            if row is not None and row.value == today:
                return False
            if row is None:
                db.add(Setting(key=row_key, value=today))
            else:
                row.value = today
            db.commit()
        from .orders import mailer
        sent = mailer.send(s.owner_email, subject, body)
        log.warning("alert %s (%s): %s", key, "mailed" if sent else "NOT mailed, SMTP not set", subject)
        return sent
    except Exception:
        log.exception("alert %s failed", key)
        return False


def backup_status(directory: str | None = None) -> tuple[bool, str]:
    """(ok, text). Not configured (BACKUP_DIR empty) counts as ok: dev and tests have no backup volume."""
    directory = directory if directory is not None else os.environ.get("BACKUP_DIR", "").strip()
    if not directory:
        return True, "nicht konfiguriert"
    files = sorted(Path(directory).glob("*.sql.gz"), key=lambda p: p.stat().st_mtime) if Path(directory).is_dir() else []
    if not files:
        return False, f"Keine Sicherung in {directory} gefunden."
    age_h = (datetime.now(timezone.utc).timestamp() - files[-1].stat().st_mtime) / 3600
    if age_h > BACKUP_MAX_AGE_HOURS:
        return False, f"Die neueste Sicherung ({files[-1].name}) ist {age_h:.0f} Stunden alt."
    return True, f"{files[-1].name}, {age_h:.0f} Stunden alt"


def check_backup(s: Settings | None = None) -> bool:
    ok, text = backup_status()
    if not ok:
        alert_once("backup", "Felix: Datenbank-Sicherung fehlt",
                   f"{text}\n\nPrüfen: docker compose logs backup (auf dem Server). Wiederherstellen: tools/backup/README.md.", s)
    return ok


def tick(every_seconds: int = 3600) -> None:
    """Called by the sweeper every few minutes; does the real check at most once per hour."""
    global _last_check
    import time
    now = time.time()
    if now - _last_check < every_seconds:
        return
    _last_check = now
    try:
        check_backup()
    except Exception:
        log.exception("monitor tick failed")
