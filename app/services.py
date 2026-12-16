"""Small helpers shared by routes: audit log and the global kill switch."""
from sqlalchemy.orm import Session

from .models import AuditLog, Setting

KILL_SWITCH = "automation_stopped"


def audit(db: Session, actor: str, action: str, detail: str = "") -> None:
    db.add(AuditLog(actor=actor, action=action, detail=detail[:4000]))
    db.commit()


def automation_stopped(db: Session) -> bool:
    row = db.get(Setting, KILL_SWITCH)
    return row is not None and row.value == "1"


def set_automation_stopped(db: Session, stopped: bool) -> None:
    row = db.get(Setting, KILL_SWITCH)
    if row is None:
        row = Setting(key=KILL_SWITCH, value="0")
        db.add(row)
    row.value = "1" if stopped else "0"
    db.commit()
