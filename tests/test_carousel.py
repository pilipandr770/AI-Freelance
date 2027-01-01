import base64
import io
import json
from urllib.parse import parse_qs

import httpx
import pytest
from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.media import carousel as cmod
from app.media import gemini, slides
from app.models import Carousel, Connection, Draft
from tests.test_admin import _mock, connect_meta
from tests.test_orders import setting

PLAN = {"caption": "Sieht Sie die KI? Drei schnelle Checks. #KI",
        "slides": [{"headline": "Sieht Sie die KI?", "body": "Drei Checks für Ihre Website.", "image_prompt": "a lighthouse"},
                   {"layout": "visual", "headline": "1. Öffnungszeiten klar?", "body": "Größte Hürde: fehlende Fakten.", "image_prompt": "clock"},
                   {"headline": "2. Angebot im ersten Satz", "body": "", "image_prompt": "a sign"},
                   {"headline": "Mehr auf felix.andrii-it.de", "body": "", "image_prompt": ""}]}


def png(w=64, h=80, color=(40, 80, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, "PNG")
    return out.getvalue()


def fake_write(system, prompt, s, **kw):
    assert "Anzahl Folien: 4" in prompt
    return json.dumps(PLAN, ensure_ascii=False), {"models": ["claude-opus-5-5"], "api_cost_usd": 0.02, "api_cost_eur": 0.018}


def test_slide_render_size_and_label():
    data = slides.render("Größe zählt – Übung macht ß", "Körper " * 40, index=2, total=5, background=png())
    img = Image.open(io.BytesIO(data))
    assert img.size == (1080, 1350) and img.format == "JPEG"


def test_gemini_parses_interactions_and_legacy_shapes():
    raw = png()
    b64 = base64.b64encode(raw).decode()
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [
            {"type": "text", "text": "hier"}, {"type": "image", "data": b64}]}]})

    with setting(gemini_api_key="g-key"):
        out = gemini.generate_image("a lighthouse", settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert out == raw
    body = json.loads(seen[0].content)
    assert body["model"] == settings.gemini_image_model and body["response_format"]["aspect_ratio"] == "4:5"
    assert "no text" in body["input"].lower() and seen[0].headers["x-goog-api-key"] == "g-key"
    assert gemini._find_image({"candidates": [{"content": {"parts": [{"inlineData": {"data": b64}}]}}]}) == b64
    assert gemini._find_image({"output_image": {"data": b64}}) == b64


def test_gemini_errors_never_leak_key():
    handler = lambda req: httpx.Response(400, json={"error": {"message": "bad request"}})  # noqa: E731
    with setting(gemini_api_key="g-secret"), pytest.raises(gemini.ImageError) as exc:
        gemini.generate_image("x", settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert "bad request" in str(exc.value) and "g-secret" not in str(exc.value)
    with setting(gemini_api_key=""), pytest.raises(gemini.ImageError):
        gemini.generate_image("x", settings)


def test_build_limits_images_and_survives_failed_picture():
    painted = []

    def paint(prompt):
        painted.append(prompt)
        if prompt == "clock":
            raise gemini.ImageError("blockiert")
        return png()

    out = cmod.build(7, "KI-Sichtbarkeit", "", 4, 2, settings, write=fake_write, paint=paint)
    assert painted[0].startswith("a lighthouse") and painted.count("clock") == cmod.PAINT_TRIES  # retried, then given up
    assert [s["ai_image"] for s in out["slides"]] == [True, False, False, False]
    assert [s["layout"] for s in out["slides"]] == ["cover", "text", "text", "cta"]  # failed picture -> text slide, no empty frame
    assert out["cost"]["images"] == 1 and "blockiert" in out["cost"]["image_errors"][0]
    for s in out["slides"]:
        assert cmod.NAME_RE.match(s["file"]) and (cmod.media_dir(7) / s["file"]).is_file()


def test_visual_without_picture_is_not_an_empty_frame():
    sl = {"layout": "visual", "headline": "Titel", "body": "Text"}
    assert slides.render_slide(sl, index=2, total=4) == slides.render_slide({**sl, "layout": "text"}, index=2, total=4)


def test_plan_rejects_garbage():
    with pytest.raises(cmod.CarouselError):
        cmod._parse_plan("kein json", 4, 1)
    with pytest.raises(cmod.CarouselError):
        cmod._parse_plan('{"slides": [{"headline": "nur eine"}]}', 4, 1)


def _fake_builder(cid, topic, notes, n, k, s):
    return cmod.build(cid, topic, notes, n, k, s, write=fake_write, paint=lambda p: png())


def test_carousel_to_draft_and_publish_instagram_facebook(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    c = logged_in
    app.state.carousel_builder = _fake_builder
    try:
        r = c.post("/admin/carousels", data={"topic": "KI-Sichtbarkeit", "slide_count": "4", "image_count": "2",
                                             "csrf": c.csrf})
    finally:
        app.state.carousel_builder = None
    assert r.status_code == 303
    with SessionLocal() as db:
        car = db.query(Carousel).one()
        assert car.status == "ready", car.error
        draft = db.get(Draft, car.draft_id)
        assert draft.created_by == "agent" and draft.ai_generated_media and draft.status == "draft"
        fb = db.query(Connection).filter_by(platform="facebook").one()
        ig = db.query(Connection).filter_by(platform="instagram").one()
        links = cmod.urls(car)
        assert set(draft.targets.split(",")) == {str(fb.id), str(ig.id)}  # ticked by default
    assert len(links) == 4 and links[0].startswith("https://felix.example/media/c")

    # slides are publicly reachable (Meta downloads them), but nothing else in the media folder
    name = links[0].rsplit("/", 1)[1]
    r = c.get(f"/media/c{car.id}/{name}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert c.get(f"/media/c{car.id}/..%2F..%2Fsecret.jpg").status_code == 404
    assert c.get(f"/media/c{car.id}/00-nope.jpg").status_code == 404
    assert "Folie 4 von 4" in c.get(f"/admin/drafts/{draft.id}").text

    c.post(f"/admin/drafts/{draft.id}/targets", data={"targets": [str(fb.id), str(ig.id)], "csrf": c.csrf})
    c.post(f"/admin/drafts/{draft.id}/approve", data={"csrf": c.csrf})

    def handler(req):
        calls.append(req)
        path = req.url.path
        form = parse_qs(req.content.decode()) if req.content else {}
        if path.endswith("/p1/photos"):
            assert form["published"] == ["false"]
            return httpx.Response(200, json={"id": f"ph{len(calls)}"})
        if path.endswith("/p1/feed"):
            assert len(json.loads(form["attached_media"][0])) == 4
            return httpx.Response(200, json={"id": "p1_carousel"})
        if path.endswith("/ig1/media"):
            if form.get("media_type") == ["CAROUSEL"]:
                assert len(form["children"][0].split(",")) == 4 and "KI-generiert" in form["caption"][0]
                return httpx.Response(200, json={"id": "carousel1"})
            assert form["is_carousel_item"] == ["true"]
            return httpx.Response(200, json={"id": f"item{len(calls)}"})
        if req.method == "GET":
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if path.endswith("/ig1/media_publish"):
            assert form["creation_id"] == ["carousel1"]
            return httpx.Response(200, json={"id": "igcarousel"})
        return httpx.Response(404, json={"error": {"message": "unexpected " + path}})

    _mock(handler)
    with setting(instagram_carousels=True):
        r = c.post(f"/admin/drafts/{draft.id}/publish", data={"csrf": c.csrf})
    assert r.status_code == 303
    page = c.get(f"/admin/drafts/{draft.id}").text
    assert "igcarousel" in page and "p1_carousel" in page and "published" in page


def test_carousel_blocked_by_kill_switch(logged_in):
    c = logged_in
    c.post("/admin/stop", data={"csrf": c.csrf})
    assert c.post("/admin/carousels", data={"topic": "x", "csrf": c.csrf}).status_code == 423


def test_carousel_needs_login(client):
    assert client.post("/admin/carousels", data={"topic": "x"}).status_code in (303, 401, 403)


def test_threads_carousel():
    from app.platforms.threads import ThreadsProvider
    calls = []

    def handler(req):
        calls.append(req)
        form = parse_qs(req.content.decode()) if req.content else {}
        if req.method == "GET":
            return httpx.Response(200, json={"status": "FINISHED"})
        if req.url.path.endswith("/threads_publish"):
            return httpx.Response(200, json={"id": "th1"})
        if form.get("media_type") == ["CAROUSEL"]:
            assert form["children"] == ["i1,i2"]
            return httpx.Response(200, json={"id": "car"})
        return httpx.Response(200, json={"id": f"i{sum(1 for x in calls if x.method == 'POST')}"})

    p = ThreadsProvider(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    p.sleep = lambda s: None
    assert p.publish_media("threads", "u1", "tok", "Hallo", ["https://a/1.png", "https://a/2.png"]) == "th1"


def test_every_layout_renders():
    plan = cmod._parse_plan(json.dumps({"kicker": "Tipp", "slides": [
        {"layout": "cover", "headline": "Haken", "image_prompt": "a door"},
        {"layout": "big", "big": "31.12.", "headline": "Datum", "body": "Was es heißt."},
        {"layout": "step", "big": "1", "headline": "Schritt", "body": "Tun."},
        {"layout": "list", "headline": "Liste", "items": ["eins", "- nicht das"]},
        {"layout": "compare", "headline": "Vergleich", "left": {"title": "A", "items": ["a"]}, "right": {"title": "B", "items": ["b"]}},
        {"layout": "quote", "headline": "Ein Satz.", "body": "Quelle"},
        {"layout": "visual", "headline": "Bild", "body": "Text " * 60, "image_prompt": "a key"},
        {"layout": "compare", "headline": "kaputt"},
        {"layout": "list", "headline": "Ende"}]}), 10, 2)
    layouts = [s["layout"] for s in plan["slides"]]
    assert layouts == ["cover", "big", "step", "list", "compare", "quote", "visual", "text", "cta"]
    assert plan["kicker"] == "Tipp" and plan["slides"][6]["image_prompt"] == "a key"
    for i, sl in enumerate(plan["slides"], 1):
        bg = png() if sl["image_prompt"] else None
        img = Image.open(io.BytesIO(slides.render_slide(sl, index=i, total=9, background=bg, kicker="Tipp", url="x.de")))
        assert img.size == (1080, 1350) and img.format == "JPEG"


def test_pictures_only_for_cover_and_visual():
    plan = cmod._parse_plan(json.dumps({"slides": [
        {"layout": "cover", "headline": "a", "image_prompt": "p1"}, {"layout": "list", "headline": "b", "items": ["x"], "image_prompt": "p2"},
        {"layout": "visual", "headline": "c", "image_prompt": "p3"}, {"layout": "visual", "headline": "d", "image_prompt": "p4"},
        {"layout": "cta", "headline": "e"}]}), 6, 2)
    assert [s["image_prompt"] for s in plan["slides"]] == ["p1", "", "p3", "", ""]
    assert plan["slides"][3]["layout"] == "text"  # a picture card without picture becomes a text slide



def test_hashtags_per_network():
    from app.platforms.base import limit_hashtags
    text = "Haken.\n\nFrage?\n\n#Websicherheit #PHP82 #Kleinunternehmen #WordPress #FelixKI"
    assert limit_hashtags(text, "instagram") == text
    assert limit_hashtags(text, "threads") == "Haken.\n\nFrage?\n\n#Websicherheit"
    assert limit_hashtags(text + " #sechs", "instagram") == text
    assert limit_hashtags(text, "facebook").endswith("Frage?\n\n#Websicherheit #PHP82 #Kleinunternehmen")
    assert limit_hashtags("Preis 28 € & mehr: felix.andrii-it.de/#angebote", "threads") == "Preis 28 € & mehr: felix.andrii-it.de/#angebote"
    assert limit_hashtags(text, "unknown") == text


def _ready_draft(c, topic):
    """A ready 4-slide carousel draft aimed at Facebook and Instagram, approved."""
    app.state.carousel_builder = _fake_builder
    try:
        c.post("/admin/carousels", data={"topic": topic, "slide_count": "4", "image_count": "2", "csrf": c.csrf})
    finally:
        app.state.carousel_builder = None
    with SessionLocal() as db:
        draft = db.scalars(__import__("sqlalchemy").select(Draft).order_by(Draft.id.desc())).first()
        ids = [str(x.id) for x in db.query(Connection).filter(Connection.platform.in_(["facebook", "instagram"])).all()]
        did = draft.id
    c.post(f"/admin/drafts/{did}/targets", data={"targets": ids, "csrf": c.csrf})
    c.post(f"/admin/drafts/{did}/approve", data={"csrf": c.csrf})
    return did


def _ig_handler(calls, ig_error=None):
    def handler(req):
        calls.append(req)
        path = req.url.path
        form = parse_qs(req.content.decode()) if req.content else {}
        if path.endswith("/p1/photos"):
            return httpx.Response(200, json={"id": f"ph{len(calls)}"})
        if path.endswith("/p1/feed"):
            return httpx.Response(200, json={"id": "p1_carousel"})
        if "/ig1/" in path and ig_error:
            return httpx.Response(403, json={"error": ig_error})
        if path.endswith("/ig1/media"):
            return httpx.Response(200, json={"id": "carousel1" if form.get("media_type") == ["CAROUSEL"] else f"item{len(calls)}"})
        if req.method == "GET":
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if path.endswith("/ig1/media_publish"):
            return httpx.Response(200, json={"id": "igcarousel"})
        return httpx.Response(404, json={"error": {"message": "unexpected " + path}})
    return handler


def test_instagram_carousels_off_skips_instagram_but_not_facebook(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    did = _ready_draft(logged_in, "Aus")
    _mock(_ig_handler(calls))
    with setting(instagram_carousels=False):
        logged_in.post(f"/admin/drafts/{did}/publish", data={"csrf": logged_in.csrf})
    page = logged_in.get(f"/admin/drafts/{did}").text
    assert "p1_carousel" in page and "INSTAGRAM_CAROUSELS" in page and "igcarousel" not in page
    assert not any(r.url.path.endswith(("/ig1/media", "/ig1/media_publish")) for r in calls)
    with SessionLocal() as db:
        assert db.get(Draft, did).status == "published"  # the skip does not make the draft "failed"


def test_instagram_carousels_on_one_per_day(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    first = _ready_draft(logged_in, "Eins")
    second = _ready_draft(logged_in, "Zwei")
    _mock(_ig_handler(calls))
    with setting(instagram_carousels=True, instagram_carousels_per_day=1):
        logged_in.post(f"/admin/drafts/{first}/publish", data={"csrf": logged_in.csrf})
        logged_in.post(f"/admin/drafts/{second}/publish", data={"csrf": logged_in.csrf})
    assert "igcarousel" in logged_in.get(f"/admin/drafts/{first}").text
    page = logged_in.get(f"/admin/drafts/{second}").text
    assert "igcarousel" not in page and "schon 1 Karussell" in page and "p1_carousel" in page


def test_instagram_spam_answer_but_post_is_there_counts_as_published(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    did = _ready_draft(logged_in, "Da")
    with SessionLocal() as db:
        from app.main import draft_images, final_text
        from app.platforms.base import limit_hashtags, linkify
        d = db.get(Draft, did)
        caption = limit_hashtags(linkify(final_text(d), "instagram"), "instagram")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")
    base = _ig_handler(calls, ig_error={"message": "Application request limit reached", "code": 4,
                                        "error_subcode": 2207051})

    def handler(req):
        if req.method == "GET" and req.url.path.endswith("/ig1/media") and "timestamp" in str(req.url.query):
            return httpx.Response(200, json={"data": [{"id": "ig_found", "caption": caption, "timestamp": now}]})
        return base(req)
    _mock(handler)
    with setting(instagram_carousels=True):
        logged_in.post(f"/admin/drafts/{did}/publish", data={"csrf": logged_in.csrf})
    page = logged_in.get(f"/admin/drafts/{did}").text
    assert "ig_found" in page and "Spam-Verdacht" not in page
    with SessionLocal() as db:
        assert db.get(Draft, did).status == "published"


def test_instagram_spam_block_is_explained(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    did = _ready_draft(logged_in, "Spam")
    _mock(_ig_handler(calls, ig_error={"message": "Application request limit reached", "code": 4,
                                       "error_subcode": 2207051}))
    with setting(instagram_carousels=True):
        logged_in.post(f"/admin/drafts/{did}/publish", data={"csrf": logged_in.csrf})
    page = logged_in.get(f"/admin/drafts/{did}").text
    assert "Spam-Verdacht" in page and "2207051" in page and "Kontostatus" in page


def test_instagram_carousels_default_on_without_cap():
    from app.config import Settings
    s = Settings()
    assert s.instagram_carousels is True and s.instagram_carousels_per_day == 0
