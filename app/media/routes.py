"""Admin routes for carousels + public delivery of the rendered slides (Meta/Threads fetch them by URL).

Imported at the end of app.main (shares render, CSRF and owner login helpers)."""
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import app, current_owner, render, require_csrf
from ..models import Carousel, Draft, Owner
from ..services import audit, automation_stopped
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


app.include_router(router)
