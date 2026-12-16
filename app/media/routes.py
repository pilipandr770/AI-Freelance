"""Admin routes for carousels + public delivery of the rendered slides (Meta/Threads fetch them by URL).

Imported at the end of app.main (shares render, CSRF and owner login helpers)."""
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf, templates
from ..models import AvatarSet, Carousel, Draft, Owner
from ..services import audit, automation_stopped
from . import avatar as amod
from . import carousel as cmod

log = logging.getLogger("felix.media")
router = APIRouter()


def _builder():
    """Tests replace app.state.carousel_builder with a fake (no Claude / Gemini calls)."""
    return getattr(app.state, "carousel_builder", None) or cmod.build


def run_carousel(carousel_id: int) -> None:
    with SessionLocal() as db:
        c = db.get(Carousel, carousel_id)
        if c is None or c.status not in ("queued", "failed"):
            return
        if automation_stopped(db):
            c.status, c.error = "failed", "Stopp-Schalter aktiv."
            db.commit()
            return
        c.status, c.error = "running", ""
        db.commit()
        try:
            out = _builder()(c.id, c.topic, c.notes, c.slide_count, c.image_count, settings)
        except Exception as exc:  # report any failure to the owner instead of crashing the worker
            log.exception("carousel %s failed", carousel_id)
            c.status, c.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
            audit(db, "agent", "carousel_failed", f"#{c.id}: {c.error[:300]}")
            return
        c.slides_json = json.dumps(out["slides"], ensure_ascii=False)
        c.caption = out["caption"]
        c.cost_json = json.dumps(out["cost"], ensure_ascii=False)
        links = cmod.urls(c)
        draft = Draft(text=c.caption or c.topic, image_url=links[0] if links else "", ai_generated_media=True,
                      created_by="agent")
        db.add(draft)
        db.flush()
        c.draft_id = draft.id
        c.status = "ready"
        db.commit()
        audit(db, "agent", "carousel_ready", f"#{c.id} → Entwurf #{draft.id} ({len(links)} Folien)")


@router.post("/admin/carousels")
def carousel_create(request: Request, background: BackgroundTasks, topic: str = Form(...), notes: str = Form(""),
                    slide_count: int = Form(6), image_count: int = Form(2), csrf: str = Form(""),
                    owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    topic = topic.strip()[:500]
    if not topic:
        raise HTTPException(400, "Thema fehlt.")
    c = Carousel(topic=topic, notes=notes.strip()[:3000],
                 slide_count=max(2, min(int(slide_count), cmod.MAX_SLIDES)),
                 image_count=max(0, min(int(image_count), cmod.MAX_IMAGES)))
    db.add(c)
    db.commit()
    audit(db, owner.email, "carousel_requested", f"#{c.id}: {topic[:100]}")
    background.add_task(run_carousel, c.id)
    return RedirectResponse(f"/admin/carousels/{c.id}", status_code=303)


@router.get("/admin/carousels/{carousel_id}", response_class=HTMLResponse)
def carousel_view(carousel_id: int, request: Request, owner: Owner = Depends(current_owner),
                  db: Session = Depends(get_db)):
    c = db.get(Carousel, carousel_id)
    if c is None:
        raise HTTPException(404)
    return render(request, "admin/carousel.html", c=c, slides=json.loads(c.slides_json or "[]"),
                  cost=json.loads(c.cost_json or "{}"), links=cmod.urls(c))


@router.post("/admin/carousels/{carousel_id}/retry")
def carousel_retry(carousel_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                   owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    c = db.get(Carousel, carousel_id)
    if c is None:
        raise HTTPException(404)
    if c.status != "failed":
        raise HTTPException(400, "Nur fehlgeschlagene Karussells können neu gestartet werden.")
    background.add_task(run_carousel, c.id)
    return RedirectResponse(f"/admin/carousels/{c.id}", status_code=303)


@router.api_route("/media/c{carousel_id}/{name}", methods=["GET", "HEAD"])
def media_file(carousel_id: int, name: str):
    """Public on purpose: Instagram/Facebook/Threads download the slides from this URL. Names carry a random part."""
    if not cmod.NAME_RE.match(name):
        raise HTTPException(404)
    path = cmod.media_dir(carousel_id) / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400",
                                                               "X-Robots-Tag": "noindex"})


def carousel_for_draft(db: Session, draft_id: int) -> Carousel | None:
    return db.scalars(select(Carousel).where(Carousel.draft_id == draft_id)).first()


# ---------------------------------------------------------------- avatars

def _avatar_builder():
    """Tests replace app.state.avatar_builder with a fake (no Gemini calls)."""
    return getattr(app.state, "avatar_builder", None) or amod.build


def run_avatars(set_id: int) -> None:
    with SessionLocal() as db:
        a = db.get(AvatarSet, set_id)
        if a is None or a.status not in ("queued", "failed"):
            return
        if automation_stopped(db):
            a.status, a.error = "failed", "Stopp-Schalter aktiv."
            db.commit()
            return
        a.status, a.error = "running", ""
        db.commit()
        try:
            out = _avatar_builder()(a.id, a.notes, a.variant_count, settings)
        except Exception as exc:  # report to the owner instead of crashing the worker
            log.exception("avatar set %s failed", set_id)
            a.status, a.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
            db.commit()
            audit(db, "agent", "avatar_failed", f"#{a.id}: {a.error[:300]}")
            return
        a.variants_json = json.dumps(out["variants"], ensure_ascii=False)
        a.cost_json = json.dumps(out["cost"], ensure_ascii=False)
        a.status = "ready"
        db.commit()
        audit(db, "agent", "avatar_ready", f"#{a.id}: {len(amod.files(a))} Varianten")


def _avatar_set(db: Session, set_id: int) -> AvatarSet:
    a = db.get(AvatarSet, set_id)
    if a is None:
        raise HTTPException(404)
    return a


@router.post("/admin/avatars")
def avatar_create(request: Request, background: BackgroundTasks, notes: str = Form(""), variant_count: int = Form(4),
                  csrf: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    a = AvatarSet(notes=notes.strip()[:1000], variant_count=max(1, min(int(variant_count), amod.MAX_VARIANTS)))
    db.add(a)
    db.commit()
    audit(db, owner.email, "avatar_requested", f"#{a.id}: {a.variant_count} Varianten")
    background.add_task(run_avatars, a.id)
    return RedirectResponse(f"/admin/avatars/{a.id}", status_code=303)


@router.get("/admin/avatars/{set_id}", response_class=HTMLResponse)
def avatar_view(set_id: int, request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    a = _avatar_set(db, set_id)
    variants = json.loads(a.variants_json or "[]")
    return render(request, "admin/avatar.html", a=a, variants=variants, cost=json.loads(a.cost_json or "{}"),
                  sizes=list(amod.EXPORT_SIZES), flash=request.session.pop("flash", ""))


@router.post("/admin/avatars/{set_id}/retry")
def avatar_retry(set_id: int, request: Request, background: BackgroundTasks, csrf: str = Form(""),
                 owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    a = _avatar_set(db, set_id)
    if a.status != "failed":
        raise HTTPException(400, "Nur fehlgeschlagene Sätze können neu gestartet werden.")
    background.add_task(run_avatars, a.id)
    return RedirectResponse(f"/admin/avatars/{a.id}", status_code=303)


@router.post("/admin/avatars/{set_id}/use")
def avatar_use(set_id: int, request: Request, name: str = Form(...), csrf: str = Form(""),
               owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    a = _avatar_set(db, set_id)
    if name not in amod.files(a):
        raise HTTPException(404)
    amod.activate(a.id, name, settings)
    a.chosen = name
    db.commit()
    audit(db, owner.email, "avatar_activated", f"#{a.id}/{name}")
    request.session["flash"] = ("Avatar ist jetzt Website-Icon. Für Instagram, Threads, Facebook, X und LinkedIn "
                                "unten die Dateien laden und in den Profilen selbst hochladen.")
    return RedirectResponse(f"/admin/avatars/{a.id}", status_code=303)


@router.get("/admin/avatars/{set_id}/img/{name}")
def avatar_image(set_id: int, name: str, size: str = "", owner: Owner = Depends(current_owner),
                 db: Session = Depends(get_db)):
    a = _avatar_set(db, set_id)
    if name not in amod.files(a):
        raise HTTPException(404)
    if size:  # download in a platform size
        if size not in amod.EXPORT_SIZES:
            raise HTTPException(404)
        data = amod.export(a.id, name, amod.EXPORT_SIZES[size], settings)
        return Response(data, media_type="image/png", headers={
            "Content-Disposition": f'attachment; filename="felix-avatar-{size}.png"'})
    return FileResponse(amod.media_dir(a.id) / name, media_type="image/png")


_FALLBACK_ICONS: dict[str, bytes] = {}


def _icon(fname: str) -> Response:
    path = amod.active_dir() / fname
    if path.is_file():
        data = path.read_bytes()
    else:  # no avatar chosen yet: built-in logo
        if fname not in _FALLBACK_ICONS:
            from .slides import LOGO
            _FALLBACK_ICONS[fname] = amod.png_bytes(amod.square(LOGO.read_bytes(), amod.ICON_SIZES[fname]))
        data = _FALLBACK_ICONS[fname]
    return Response(data, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


def _icon_route(path: str, fname: str):
    def icon():
        return _icon(fname)
    app.add_api_route(path, icon, methods=["GET", "HEAD"], name=f"icon-{fname}")


for _fname in amod.ICON_SIZES:
    _icon_route(f"/{_fname}", _fname)
_icon_route("/favicon.ico", "favicon.png")  # browsers ask for it even with <link rel=icon>

templates.env.globals["avatar_v"] = amod.active_version


app.include_router(router)
