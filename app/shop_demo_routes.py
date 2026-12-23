"""Admin page "Schaufenster": save Felix' own SmartShop shop as the default look and reset it with one click.

Imported at the end of app.main (shares render, CSRF and owner login helpers)."""
import logging

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from . import shop_demo, shop_preview
from .config import settings
from .db import get_db
from .main import app, current_owner, render, require_csrf
from .models import Owner
from .orders.shop_import import ShopImportError
from .orders.shop_setup import ShopError
from .orders.sitecheck import UnsafeURL
from .services import audit, automation_stopped

log = logging.getLogger("felix.shop_demo")
router = APIRouter()


def _guard(request: Request, csrf: str, db: Session, shop: str) -> None:
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    if shop not in shop_demo.SHOPS:
        raise HTTPException(404, "Unbekannter Shop.")
    if not shop_demo.configured(settings, shop):
        raise HTTPException(400, f"{shop_demo.env_name(shop)} fehlt in .env.")


@router.get("/admin/schaufenster", response_class=HTMLResponse)
def page(request: Request, owner: Owner = Depends(current_owner)):
    shops = [{"key": k, "title": shop_demo.title(k), "url": shop_demo.url(settings, k), "env": shop_demo.env_name(k),
              "configured": shop_demo.configured(settings, k), "snap": shop_demo.load_default(settings, k)}
             for k in shop_demo.SHOPS]
    return render(request, "admin/schaufenster.html", shops=shops, result=request.session.pop("shop_result", None),
                  flash=request.session.pop("flash", ""))


@router.post("/admin/schaufenster/{shop}/speichern")
def save(shop: str, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
         db: Session = Depends(get_db)):
    _guard(request, csrf, db, shop)
    try:
        snap = shop_demo.save_default(settings, shop)
    except ShopError as exc:
        request.session["flash"] = f"Nicht gespeichert: {exc}"
    else:
        audit(db, "owner", "shop_default_saved", f"{shop}: {len(snap['products'])} Produkte")
        request.session["flash"] = (f"{shop_demo.title(shop)}: aktueller Zustand ist jetzt der Standard "
                                    f"({len(snap['products'])} Produkte, {len(snap['homepage_blocks'])} Kacheln).")
    return RedirectResponse("/admin/schaufenster", 303)


@router.post("/admin/schaufenster/{shop}/zuruecksetzen")
def reset(shop: str, request: Request, csrf: str = Form(""), owner: Owner = Depends(current_owner),
          db: Session = Depends(get_db)):
    _guard(request, csrf, db, shop)
    try:
        result = shop_demo.reset(settings, key=shop)
    except ShopError as exc:
        request.session["flash"] = f"Nicht zurückgesetzt: {exc}"
    else:
        audit(db, "owner", "shop_reset", f"{shop}: {len(result['done'])} ok, {len(result['failed'])} Fehler")
        result["title"] = shop_demo.title(shop)
        request.session["shop_result"] = result
    return RedirectResponse("/admin/schaufenster", 303)


@router.post("/admin/schaufenster/vorschau")
def preview(request: Request, shop_url: str = Form(""), rights: str = Form(""), csrf: str = Form(""),
            owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    _guard(request, csrf, db, "demo")
    if rights != "1":
        request.session["flash"] = "Bitte bestätigen: der Shop gehört dem Kunden und er hat die Vorschau erlaubt."
        return RedirectResponse("/admin/schaufenster", 303)
    try:
        res = shop_preview.build(settings, shop_url)
    except (ShopError, ShopImportError, UnsafeURL) as exc:
        request.session["flash"] = f"Vorschau nicht erstellt: {exc}"
    else:
        audit(db, "owner", "shop_preview", f"{res['shop']}: {res['products']} Produkte (Rechte bestätigt)")
        request.session["flash"] = (f"Vorschau von {res['shop']} im Demo-Shop: {res['products']} Produkte. "
                                    + " ".join(res["notes"]))[:1500]
    return RedirectResponse("/admin/schaufenster", 303)


app.include_router(router)
