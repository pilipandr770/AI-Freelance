"""Admin routes for carousels + public delivery of the rendered slides (Meta/Threads fetch them by URL).

Imported at the end of app.main (shares render, CSRF and owner login helpers)."""
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import SessionLocal, get_db
from ..main import _fresh_token, app, current_owner, default_targets, provider_for, render, require_csrf
from ..models import Avatar, Carousel, Connection, Draft, DraftVideo, Owner, Setting
from ..platforms.base import OAuthError, PublishError
from ..services import audit, automation_stopped
from .. import redaktion
from . import avatar as amod
from . import carousel as cmod
from . import video as vmod
from .gemini import ImageError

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
                      targets=default_targets(db, bool(links)), created_by="agent")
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


# ---------------------------------------------------------------- avatar

SITE_AVATAR = "site_avatar"


def _painter():
    """Tests replace app.state.avatar_painter with a fake `paint(prompt, reference) -> bytes`."""
    return getattr(app.state, "avatar_painter", None)


def run_avatars(ids: list[int], figure: str = "robot") -> None:
    with SessionLocal() as db:
        current = None
        row = db.get(Setting, SITE_AVATAR)
        if figure == "current" and row and amod.NAME_RE.match(row.value or ""):
            path = amod.avatar_dir() / row.value
            current = path.read_bytes() if path.is_file() else None
        for i, avatar_id in enumerate(ids):
            a = db.get(Avatar, avatar_id)
            if a is None or a.status != "pending":
                continue
            if automation_stopped(db):
                a.status, a.error = "failed", "Stopp-Schalter aktiv."
                db.commit()
                continue
            try:
                a.file = amod.paint_variant(i, a.occasion, settings, paint=_painter(), figure=figure, current=current)
                a.status = "candidate"
            except (ImageError, OSError, ValueError) as exc:
                a.status, a.error = "failed", str(exc)[:1000]
            db.commit()
        audit(db, "agent", "avatars_painted", ", ".join(f"#{i}" for i in ids))


@router.get("/admin/avatar", response_class=HTMLResponse)
def avatar_page(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    avatars = db.scalars(select(Avatar).order_by(Avatar.created_at.desc()).limit(24)).all()
    conns = db.scalars(select(Connection).where(Connection.platform.in_(("facebook", "x")))).all()
    current = db.get(Setting, SITE_AVATAR)
    return render(request, "admin/avatar.html", avatars=avatars, conns=conns,
                  current=current.value if current else "", applied={a.id: json.loads(a.applied_json or "{}")
                                                                    for a in avatars},
                  flash=request.session.pop("flash", ""))


@router.post("/admin/avatars")
def avatar_create(request: Request, background: BackgroundTasks, occasion: str = Form(""), count: int = Form(4),
                  figure: str = Form("android"), csrf: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    if not settings.gemini_api_key and _painter() is None:
        raise HTTPException(400, "GEMINI_API_KEY fehlt in .env.")
    if figure not in amod.FIGURES:
        raise HTTPException(400, "Unbekannte Figur.")
    if figure == "current" and not (db.get(Setting, SITE_AVATAR) or Setting(value="")).value:
        raise HTTPException(400, "Noch kein Avatar gewählt.")
    rows = [Avatar(occasion=occasion.strip()[:300]) for _ in range(max(1, min(int(count), amod.MAX_VARIANTS)))]
    db.add_all(rows)
    db.commit()
    audit(db, owner.email, "avatars_requested", f"{len(rows)} Varianten {occasion[:80]}")
    background.add_task(run_avatars, [r.id for r in rows], figure)
    request.session["flash"] = "Felix malt. Seite in ein bis zwei Minuten neu laden."
    return RedirectResponse("/admin/avatar", status_code=303)


@router.post("/admin/avatars/{avatar_id}/apply")
def avatar_apply(avatar_id: int, request: Request, site: bool = Form(False), targets: list[int] = Form(default=[]),
                 csrf: str = Form(""), owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """Owner's choice → set it everywhere an API allows. Each target is reported separately."""
    require_csrf(request, csrf)
    a = db.get(Avatar, avatar_id)
    if a is None or a.status not in ("candidate", "chosen") or not a.file:
        raise HTTPException(404)
    if targets and automation_stopped(db):
        raise HTTPException(423, "Alle Aktionen sind gestoppt (Stopp-Schalter).")
    result = json.loads(a.applied_json or "{}")
    if site:
        row = db.get(Setting, SITE_AVATAR) or Setting(key=SITE_AVATAR, value="")
        row.value = a.file
        db.merge(row)
        result["site"] = "ok"
    path = amod.avatar_dir() / a.file
    for conn_id in targets:
        conn = db.get(Connection, int(conn_id))
        if conn is None or conn.platform not in ("facebook", "x"):
            continue
        label = f"{conn.platform}:{conn.display_name}"
        try:
            provider = provider_for("meta" if conn.platform == "facebook" else "x")
            token = _fresh_token(db, conn, provider)
            if conn.platform == "facebook":
                provider.set_profile_picture("facebook", conn.external_id, token, amod.public_url(a.file))
            else:
                provider.set_profile_picture(token, path.read_bytes())
            result[label] = "ok"
        except (PublishError, OAuthError) as exc:
            hint = ""
            if conn.platform == "x" and "users.write" not in (conn.scopes or ""):
                hint = " (X neu verbinden: Rechte users.write und media.write fehlen)"
            elif conn.platform == "facebook" and "pages_manage_metadata" not in (conn.scopes or ""):
                hint = " (Facebook neu verbinden: Recht pages_manage_metadata fehlt)"
            result[label] = f"Fehler: {exc}"[:500] + hint
    a.status = "chosen"
    a.applied_json = json.dumps(result, ensure_ascii=False)
    db.commit()
    audit(db, owner.email, "avatar_applied", f"#{a.id}: " + "; ".join(f"{k} {v[:80]}" for k, v in result.items()))
    request.session["flash"] = "Erledigt: " + "; ".join(f"{k}: {v}" for k, v in result.items())
    return RedirectResponse("/admin/avatar", status_code=303)


@router.api_route("/media/avatars/{name}", methods=["GET", "HEAD"])
def avatar_file(name: str):
    """Public: Facebook downloads the picture from this URL; the website uses it as favicon/og:image."""
    if not amod.NAME_RE.match(name):
        raise HTTPException(404)
    path = amod.avatar_dir() / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@router.api_route("/avatar.jpg", methods=["GET", "HEAD"])
def site_avatar(db: Session = Depends(get_db)):
    row = db.get(Setting, SITE_AVATAR)
    path = amod.avatar_dir() / row.value if row and amod.NAME_RE.match(row.value or "") else None
    if path is not None and path.is_file():
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})
    return FileResponse(amod.LOGO, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


def carousel_for_draft(db: Session, draft_id: int) -> Carousel | None:
    return db.scalars(select(Carousel).where(Carousel.draft_id == draft_id)).first()


# ------------------------------------------------------------------ videos (Reels / video posts)

@router.get("/admin/videos", response_class=HTMLResponse)
def videos_page(request: Request, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    rows = db.execute(select(DraftVideo, Draft).join(Draft, Draft.id == DraftVideo.draft_id)
                      .order_by(DraftVideo.id.desc()).limit(50)).all()
    return render(request, "admin/videos.html", rows=rows, max_mb=settings.video_max_mb)


@router.post("/admin/videos")
def video_upload(request: Request, text: str = Form(...), file: UploadFile = File(...), csrf: str = Form(""),
                 owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    require_csrf(request, csrf)
    text = text.strip()[:5000]
    if not text:
        raise HTTPException(400, "Bitte einen Begleittext eingeben.")
    draft = Draft(text=text, ai_generated_media=True, targets=default_targets(db, True),
                  created_by="owner")  # video clips are AI-made: label them
    db.add(draft)
    db.flush()
    video = DraftVideo(draft_id=draft.id, file="pending")
    db.add(video)
    db.flush()
    try:
        video.file, video.size_bytes = vmod.save(video.id, file)
    except vmod.VideoError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    db.commit()
    audit(db, owner.email, "video_uploaded", f"Entwurf #{draft.id}: {video.size_bytes // 1024} KB")
    return RedirectResponse(f"/admin/drafts/{draft.id}", status_code=303)


@router.api_route("/media/v{video_id}/{name}", methods=["GET", "HEAD"])
def video_file(video_id: int, name: str):
    """Public on purpose: Instagram/Facebook/Threads download the video from this URL. Names carry a random part."""
    if not vmod.NAME_RE.match(name):
        raise HTTPException(404)
    path = vmod.video_dir(video_id) / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "public, max-age=86400"})


def video_for_draft(db: Session, draft_id: int) -> DraftVideo | None:
    return db.scalars(select(DraftVideo).where(DraftVideo.draft_id == draft_id)).first()


app.include_router(router)


# ---------------------------------------------------------------- Redaktion (daily topics, owner approves everything)

def _redaktion_notify(text: str) -> None:
    try:
        from ..inbox.routes import _notify
        _notify(text)
    except Exception:
        log.exception("could not notify the owner")


@router.post("/admin/redaktion/run")
def redaktion_run(request: Request, background: BackgroundTasks, csrf: str = Form(""),
                  owner: Owner = Depends(current_owner), db: Session = Depends(get_db)):
    """Build today's carousels now (same rules and daily limit as the automatic run)."""
    require_csrf(request, csrf)
    if automation_stopped(db):
        raise HTTPException(423, "Stopp-Schalter aktiv.")
    audit(db, owner.email, "redaktion_run", "manuell")
    background.add_task(redaktion.run_day, SessionLocal, run_carousel, _redaktion_notify, settings, force=True)
    return RedirectResponse("/", status_code=303)


def _start_redaktion() -> None:
    if settings.redaktion_enabled:
        redaktion.Scheduler(SessionLocal, run_carousel, _redaktion_notify, settings).start()


app.router.on_startup.append(_start_redaktion)
