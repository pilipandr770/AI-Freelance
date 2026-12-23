"""Admin page "Schaufenster": save Felix' own SmartShop shop as the default look and reset it with one click.

Imported at the end of app.main (shares render, CSRF and owner login helpers)."""
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from . import shop_demo
from .config import settings
from .db import get_db
from .main import app, current_owner, render, require_csrf
from .models import Owner
from .orders.shop_setup import ShopError
from .services import audit, automation_stopped

log = logging.getLogger("felix.shop_demo")
router = APIRouter()


def _guard(request: Request, csrf: str, db: Session) -> None:
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    if not shop_demo.configured(settings):
        raise HTTPException(400, "FELIX_SHOP_TOKEN fehlt in .env.")


@router.get("/admin/schaufenster", response_class=HTMLResponse)
def page(request: Request, owner: Owner = Depends(current_owner)):
    snap = shop_demo.load_default(settings)
    return render(request, "admin/schaufenster.html", configured=shop_demo.configured(settings), snap=snap,
                  shop_url=settings.felix_shop_url, result=request.session.pop("shop_result", None),
                  flash=request.session.pop("flash", ""))


@router.post("/admin/schaufenster/speichern")
def save(request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    _guard(request, csrf, db)
    try:
        snap = shop_demo.save_default(settings)
    except ShopError as exc:
        request.session["flash"] = f"Nicht gespeichert: {exc}"
    else:
        audit(db, "owner", "shop_default_saved", f"{len(snap['products'])} Produkte")
        request.session["flash"] = f"Aktueller Zustand ist jetzt der Standard ({len(snap['products'])} Produkte, {len(snap['homepage_blocks'])} Kacheln)."
    return RedirectResponse("/admin/schaufenster", 303)


@router.post("/admin/schaufenster/zuruecksetzen")
def reset(request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    _guard(request, csrf, db)
    try:
        result = shop_demo.reset(settings)
    except ShopError as exc:
        request.session["flash"] = f"Nicht zurückgesetzt: {exc}"
    else:
        audit(db, "owner", "shop_reset", f"{len(result['done'])} ok, {len(result['failed'])} Fehler")
        request.session["shop_result"] = result
    return RedirectResponse("/admin/schaufenster", 303)


app.include_router(router)
