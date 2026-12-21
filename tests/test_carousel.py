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
                   {"headline": "1. Öffnungszeiten klar?", "body": "Größte Hürde: fehlende Fakten.", "image_prompt": "clock"},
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


def test_build_paints_cover_and_motif_sheet_and_survives_failed_picture():
    painted = []
    plan = {"caption": "x", "slides": [
        {"layout": "cover", "headline": "Haken", "image_prompt": "a lighthouse"},
        {"layout": "point", "headline": "Eins", "motif": "clock"},
        {"layout": "chat", "headline": "Beispiel", "items": ["Frage?", "Antwort."]},
        {"layout": "point", "headline": "Zwei", "motif": "sign"},
        {"layout": "cta", "headline": "Speichern"}]}

    def write(system, prompt, s, **kw):
        return json.dumps(plan), {"api_cost_eur": 0.01}

    def paint(prompt):
        painted.append(prompt)
        return png(640, 800)

    out = cmod.build(7, "Thema", "", 5, 2, settings, write=write, paint=paint)
    assert len(painted) == 2 and "a lighthouse" in painted[0]
    assert "top left: clock" in painted[1] and "top right: sign" in painted[1]
    assert [s["ai_image"] for s in out["slides"]] == [True, True, False, True, False]
    for s in out["slides"]:
        assert cmod.NAME_RE.match(s["file"]) and (cmod.media_dir(7) / s["file"]).is_file()

    def blocked(prompt):
        raise gemini.ImageError("blockiert")

    out = cmod.build(8, "Thema", "", 5, 2, settings, write=write, paint=blocked)
    assert out["cost"]["images"] == 0 and "blockiert" in out["cost"]["image_errors"][0]
    assert all((cmod.media_dir(8) / s["file"]).is_file() for s in out["slides"])


@pytest.mark.parametrize("layout", slides.LAYOUTS)
def test_every_layout_renders_long_german_text(layout):
    long = "Donaudampfschifffahrtsgesellschaftskapitän prüft Öffnungszeiten 🚀 " * 8
    data = slides.render(long, long, index=2, total=8, layout=layout, items=[long] * 4, address="felix.andrii-it.de")
    assert Image.open(io.BytesIO(data)).size == (1080, 1350)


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


def test_pictures_use_the_portrait_the_owner_picked(client):
    from app.media import avatar
    from app.models import Setting
    with SessionLocal() as db:
        assert avatar.reference(db, settings)[1] == "image/png"  # nothing picked yet: the logo
        avatar.avatar_dir(settings).mkdir(parents=True, exist_ok=True)
        (avatar.avatar_dir(settings) / "portrait12345.jpg").write_bytes(b"portrait")
        db.merge(Setting(key=avatar.SITE_AVATAR, value="portrait12345.jpg"))
        db.commit()
        assert avatar.reference(db, settings) == (b"portrait", "image/jpeg")
