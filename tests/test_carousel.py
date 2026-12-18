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


def test_build_limits_images_and_survives_failed_picture():
    painted = []

    def paint(prompt):
        painted.append(prompt)
        if prompt == "clock":
            raise gemini.ImageError("blockiert")
        return png()

    out = cmod.build(7, "KI-Sichtbarkeit", "", 4, 2, settings, write=fake_write, paint=paint)
    assert painted == ["a lighthouse", "clock"]  # only image_count backgrounds, the third prompt is dropped
    assert [s["ai_image"] for s in out["slides"]] == [True, False, False, False]
    assert out["cost"]["images"] == 1 and "blockiert" in out["cost"]["image_errors"][0]
    for s in out["slides"]:
        assert cmod.NAME_RE.match(s["file"]) and (cmod.media_dir(7) / s["file"]).is_file()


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


def _x_handler(seen, image_type="image/png"):
    def handler(req):
        path = req.url.path
        if req.method == "GET":  # the draft image at its public URL
            seen.append(("get", str(req.url)))
            return httpx.Response(200, content=b"img", headers={"content-type": image_type})
        if path.endswith("/media/upload"):
            seen.append(("upload", req.headers["authorization"]))
            return httpx.Response(200, json={"data": {"id": f"m{sum(1 for s in seen if s[0] == 'upload')}"}})
        seen.append(("tweet", json.loads(req.content)))
        return httpx.Response(201, json={"data": {"id": "t1"}})
    return handler


def test_x_posts_carousel_with_up_to_four_images():
    from app.platforms.x import XProvider
    seen = []
    p = XProvider(settings, client=httpx.Client(transport=httpx.MockTransport(_x_handler(seen))))
    urls = [f"https://a/{i}.png" for i in range(1, 6)]
    assert p.publish_media("x", "me", "tok", "Hallo", urls) == "t1"
    assert [s[1] for s in seen if s[0] == "get"] == urls[:4]
    assert all(s[1] == "Bearer tok" for s in seen if s[0] == "upload")
    assert seen[-1] == ("tweet", {"text": "Hallo", "media": {"media_ids": ["m1", "m2", "m3", "m4"]}})


def test_x_posts_single_image_and_text_only():
    from app.platforms.x import XProvider
    seen = []
    p = XProvider(settings, client=httpx.Client(transport=httpx.MockTransport(_x_handler(seen, "image/jpeg"))))
    assert p.publish_media("x", "me", "tok", "Bild", ["https://a/1.jpg"]) == "t1"
    assert seen[-1] == ("tweet", {"text": "Bild", "media": {"media_ids": ["m1"]}})
    seen.clear()
    assert p.publish_media("x", "me", "tok", "Nur Text", []) == "t1"
    assert seen == [("tweet", {"text": "Nur Text"})]


def test_x_rejects_non_image_without_posting():
    from app.platforms.base import PublishError
    from app.platforms.x import XProvider
    seen = []
    p = XProvider(settings, client=httpx.Client(transport=httpx.MockTransport(_x_handler(seen, "text/html"))))
    with pytest.raises(PublishError, match="nicht abrufbar"):
        p.publish_media("x", "me", "tok", "Bild", ["https://a/1.png"])
    assert not [s for s in seen if s[0] == "tweet"]
