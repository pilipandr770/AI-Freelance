import io
import json

import httpx
from PIL import Image

from app import security
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.media import avatar as amod
from app.media import gemini
from app.models import Avatar, Connection
from tests.test_admin import _mock, connect_meta
from tests.test_orders import setting


def png(color=(40, 80, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (900, 700), color).save(out, "PNG")
    return out.getvalue()


def test_reference_image_is_sent_to_gemini():
    import base64
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"output_image": {"data": base64.b64encode(png()).decode()}})

    with setting(gemini_api_key="k"):
        gemini.generate_image("Style: flat", settings, aspect_ratio="1:1", reference=b"LOGO", rules=amod.RULES,
                              client=httpx.Client(transport=httpx.MockTransport(handler)))
    parts = seen[0]["input"]
    assert parts[0]["type"] == "text" and "never a photo of a human" in parts[0]["text"]
    assert parts[1] == {"type": "image", "mime_type": "image/png", "data": base64.b64encode(b"LOGO").decode()}
    assert seen[0]["response_format"]["aspect_ratio"] == "1:1"


def test_variant_is_square_jpeg():
    name = amod.paint_variant(0, "Weihnachten", settings, paint=lambda p, ref: png())
    img = Image.open(amod.avatar_dir() / name)
    assert img.size == (1080, 1080) and img.format == "JPEG" and amod.NAME_RE.match(name)


def _paint_variants(c):
    prompts = []
    app.state.avatar_painter = lambda p, ref: (prompts.append((p, ref is not None)), png())[1]
    try:
        r = c.post("/admin/avatars", data={"occasion": "Weihnachten", "count": "3", "figure": "robot",
                                           "csrf": c.csrf})
    finally:
        app.state.avatar_painter = None
    assert r.status_code == 303
    assert len(prompts) == 3 and all(has_ref for _, has_ref in prompts) and "Weihnachten" in prompts[0][0]
    assert len({p for p, _ in prompts}) == 3  # different styles
    with SessionLocal() as db:
        return [a for a in db.query(Avatar).order_by(Avatar.id).all()]


def test_paint_choose_and_set_on_site_facebook_x(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    c = logged_in
    with SessionLocal() as db:
        db.add(Connection(platform="x", external_id="u1", display_name="@FelixKIagent",
                          access_token_enc=security.encrypt("x-token"), scopes="tweet.write users.write media.write"))
        db.commit()
    avatars = _paint_variants(c)
    assert [a.status for a in avatars] == ["candidate"] * 3
    chosen = avatars[1]
    assert c.get("/avatar.jpg").headers["content-type"] == "image/png"  # logo until one is chosen
    with SessionLocal() as db:
        fb = db.query(Connection).filter_by(platform="facebook").one()
        x = db.query(Connection).filter_by(platform="x").one()

    seen = []

    def handler(req):
        seen.append(req)
        if req.url.path.endswith("/p1/picture"):
            from urllib.parse import unquote
            assert f"/media/avatars/{chosen.file}" in unquote(req.content.decode())
            return httpx.Response(200, json={"success": True})
        if req.url.path.endswith("/2/media/upload"):
            assert b"tweet_image" in req.content and req.headers["authorization"] == "Bearer x-token"
            return httpx.Response(200, json={"data": {"id": "777", "media_key": "3_777"}})
        if req.url.path.endswith("/2/users/me/profile_image"):
            assert json.loads(req.content) == {"media_id": "777"}
            return httpx.Response(200, json={"data": {"id": "u1"}})
        return httpx.Response(404, json={"error": {"message": "unexpected " + req.url.path}})

    _mock(handler)
    r = c.post(f"/admin/avatars/{chosen.id}/apply",
               data={"site": "true", "targets": [str(fb.id), str(x.id)], "csrf": c.csrf})
    assert r.status_code == 303
    with SessionLocal() as db:
        res = json.loads(db.get(Avatar, chosen.id).applied_json)
    assert res["site"] == "ok" and res["facebook:Felix KI"] == "ok" and res["x:@FelixKIagent"] == "ok"
    r = c.get("/avatar.jpg")
    assert r.headers["content-type"] == "image/jpeg"
    assert r.content == (amod.avatar_dir() / chosen.file).read_bytes()
    assert 'rel="icon" href="/avatar.jpg"' in c.get("/").text
    assert "avatar_applied" in c.get("/admin/log").text


def test_x_without_new_scopes_gets_reconnect_hint(logged_in):
    c = logged_in
    with SessionLocal() as db:
        db.add(Connection(platform="x", external_id="u1", display_name="@FelixKIagent",
                          access_token_enc=security.encrypt("x-token"), scopes="tweet.write"))
        db.commit()
        x = db.query(Connection).filter_by(platform="x").one()
    a = _paint_variants(c)[0]
    _mock(lambda req: httpx.Response(403, json={"error": "Forbidden"}))
    c.post(f"/admin/avatars/{a.id}/apply", data={"targets": [str(x.id)], "csrf": c.csrf})
    with SessionLocal() as db:
        res = json.loads(db.get(Avatar, a.id).applied_json)
    assert "neu verbinden" in res["x:@FelixKIagent"] and "site" not in res


def test_avatar_file_route_rejects_bad_names(client):
    assert client.get("/media/avatars/..%2Fsecret.jpg").status_code == 404
    assert client.get("/media/avatars/short.jpg").status_code == 404


def test_avatar_admin_needs_login_and_kill_switch(client, logged_in):
    from fastapi.testclient import TestClient
    anon = TestClient(app, follow_redirects=False)
    assert anon.post("/admin/avatars", data={"count": "1"}).status_code in (303, 401, 403)
    logged_in.post("/admin/stop", data={"csrf": logged_in.csrf})
    assert logged_in.post("/admin/avatars", data={"count": "1", "csrf": logged_in.csrf}).status_code == 423


def test_x_scopes_include_profile_rights():
    from app.platforms.x import SCOPES
    assert "users.write" in SCOPES and "media.write" in SCOPES


def test_android_has_no_reference_and_strict_rules():
    seen = []

    def paint(p, ref):
        seen.append((p, ref))
        return png()

    amod.paint_variant(0, "", settings, paint=paint, figure="android")
    assert seen[0][1] is None and "hooded android" in seen[0][0]
    assert "not a photograph" in amod.ANDROID_RULES and "does not resemble any real" in amod.ANDROID_RULES


def test_current_figure_uses_chosen_avatar_as_reference(logged_in):
    c = logged_in
    assert c.post("/admin/avatars", data={"figure": "current", "count": "1", "csrf": c.csrf}).status_code == 400
    a = _paint_variants(c)[0]
    c.post(f"/admin/avatars/{a.id}/apply", data={"site": "true", "csrf": c.csrf})
    chosen = (amod.avatar_dir() / a.file).read_bytes()
    refs = []
    app.state.avatar_painter = lambda p, ref: (refs.append(ref), png())[1]
    try:
        c.post("/admin/avatars", data={"figure": "current", "occasion": "Silvester", "count": "2", "csrf": c.csrf})
    finally:
        app.state.avatar_painter = None
    assert refs == [chosen, chosen]
    assert c.post("/admin/avatars", data={"figure": "alien", "csrf": c.csrf}).status_code == 400


def test_meta_requests_page_picture_permission():
    from app.platforms.meta import SCOPES
    assert "pages_manage_metadata" in SCOPES
