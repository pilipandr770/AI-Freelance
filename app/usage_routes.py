"""Admin page /admin/api-kosten: API spending (today, week, month, total) by provider, task and model, plus the model
chosen for each task. Imported at the end of app.main."""
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import monitor, usage
from .config import settings
from .db import get_db
from .main import app, current_owner, render, require_csrf
from .models import ApiUsage, Owner, Setting
from .services import audit


def _sum(db: Session, since: datetime | None = None) -> tuple[float, int]:
    q = select(func.coalesce(func.sum(ApiUsage.cost_eur), 0.0), func.count(ApiUsage.id))
    if since is not None:
        q = q.where(ApiUsage.created_at >= since)
    cost, n = db.execute(q).one()
    return float(cost), int(n)


def _group(db: Session, column, since: datetime | None):
    q = select(column, func.sum(ApiUsage.cost_eur), func.count(ApiUsage.id), func.sum(ApiUsage.input_tokens),
               func.sum(ApiUsage.output_tokens)).group_by(column).order_by(func.sum(ApiUsage.cost_eur).desc())
    if since is not None:
        q = q.where(ApiUsage.created_at >= since)
    return [{"key": k or "-", "eur": float(c or 0), "calls": n, "in": int(i or 0), "out": int(o or 0)}
            for k, c, n, i, o in db.execute(q).all()]


@app.get("/admin/api-kosten", response_class=HTMLResponse)
def api_costs(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    periods = [("Heute", _sum(db, day)), ("7 Tage", _sum(db, now - timedelta(days=7))),
               ("Dieser Monat", _sum(db, month)), ("Gesamt", _sum(db))]
    rows = db.scalars(select(ApiUsage).where(ApiUsage.created_at >= now - timedelta(days=30))).all()
    per_day: dict[str, float] = {}
    for r in rows:
        key = r.created_at.strftime("%d.%m.")
        per_day[key] = per_day.get(key, 0.0) + r.cost_eur
    chosen = {s.key.removeprefix(usage.SETTING_PREFIX): s.value
              for s in db.scalars(select(Setting).where(Setting.key.like(usage.SETTING_PREFIX + "%"))).all()}
    routing = [{"task": t, "label": label, "model": usage.model_for(t), "forced": t in chosen}
               for t, (label, _) in usage.TASKS.items()]
    last = db.scalars(select(ApiUsage).order_by(ApiUsage.id.desc()).limit(40)).all()
    return render(request, "admin/api_kosten.html", periods=periods, by_provider=_group(db, ApiUsage.provider, month),
                  by_task=_group(db, ApiUsage.task, month), by_model=_group(db, ApiUsage.model, month),
                  total_by_task=_group(db, ApiUsage.task, None), per_day=sorted(per_day.items(), key=lambda kv: kv[0][3:] + kv[0][:2]),
                  caps=(settings.api_daily_cap_eur, settings.api_monthly_cap_eur), backup=monitor.backup_status(),
                  routing=routing, models=usage.choices(), last=last, flash=request.session.pop("flash", ""))


@app.post("/admin/api-kosten/modell")
def set_model(request: Request, task: str = Form(...), model: str = Form(""), csrf: str = Form(""),
              owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if task not in usage.TASKS or (model and model not in usage.choices()):
        raise HTTPException(400, "Unbekannte Aufgabe oder unbekanntes Modell.")
    key = usage.SETTING_PREFIX + task
    row = db.get(Setting, key)
    if not model:  # back to the default
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(Setting(key=key, value=model))
    else:
        row.value = model
    db.commit()
    audit(db, owner.email, "model_changed", f"{task} -> {model or 'Standard'}")
    request.session["flash"] = "Modell gespeichert."
    return RedirectResponse("/admin/api-kosten", status_code=303)


@app.post("/admin/api-kosten/buchen")
def book_manual(request: Request, provider: str = Form(...), task: str = Form(...), eur: float = Form(...),
                note: str = Form(""), csrf: str = Form(""), owner: Owner = Depends(current_owner),
                db: Session = Depends(get_db)):
    """Costs the code cannot see (Google Flow credits, Astrolog, subscriptions): the owner books them by hand."""
    require_csrf(request, csrf)
    if not (0 <= eur <= 10000) or not provider.strip() or not task.strip():
        raise HTTPException(400, "Ungültige Angaben.")
    db.add(ApiUsage(provider=provider.strip()[:32].lower(), task=task.strip()[:48], cost_eur=round(eur, 4), note=note.strip()[:200]))
    db.commit()
    audit(db, owner.email, "usage_booked", f"{provider.strip()[:32]} {task.strip()[:48]} {eur:.2f} EUR")
    request.session["flash"] = "Gebucht."
    return RedirectResponse("/admin/api-kosten", status_code=303)
