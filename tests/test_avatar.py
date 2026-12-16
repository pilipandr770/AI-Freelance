import io
import json

import httpx
import pytest
from PIL import Image

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.media import avatar as amod
from app.media import gemini
from app.models import AvatarSet
from tests.test_orders import setting


def png(w=900, h=700, color=(43, 80, 232)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, "PNG")
    return out.getvalue()


def test_square_crop_and_icons():
    img = amod.square(png(), 512)
    assert img.size == (512, 512)
    with pytest.raises(amod.AvatarError):
        amod.square(b"not an image", 32)


def test_gemini_gets_avatar_rules_and_square_format():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        import base64
        return httpx.Response(200, json={"output_image": {"data": base64.b64encode(png()).decode()}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with setting(gemini_api_key="g-key"):
        out = amod.build(3, "mit Mütze", 2, settings,
                         paint=lambda p: gemini.generate_image(p, settings, aspect_ratio="1:1", rules=amod.RULES,
                                                               client=client))
    assert len(amod.files(AvatarSet(variants_json=json.dumps(out["variants"])))) == 2
    body = seen[0]
    assert body["response_format"]["aspect_ratio"] == "1:1"
    assert "NON-HUMAN" in body["input"] and "no text" in body["input"].lower() and "mit Mütze" in body["input"]
    assert "lower half" not in body["input"]  # carousel rules are not mixed in


def test_build_survives_failed_variant_and_fails_when_all_fail():
    calls = []

    def paint(prompt):
        calls.append(prompt)
        if len(calls) == 2:
            raise gemini.ImageError("blockiert")
        return png()

    out = amod.build(4, "", 3, settings, paint=paint)
    assert [("file" in v) for v in out["variants"]] == [True, False, True]
    assert out["cost"]["images"] == 2 and "blockiert" in out["variants"][1]["error"]
    for v in out["variants"]:
        if v.get("file"):
            assert amod.NAME_RE.match(v["file"]) and (amod.media_dir(4) / v["file"]).is_file()

    def broken(prompt):
        raise gemini.ImageError("kein Kontingent")

    with pytest.raises(amod.AvatarError, match="kein Kontingent"):
        amod.build(5, "", 2, settings, paint=broken)


def _fake_builder(set_id, notes, count, s):
    return amod.build(set_id, notes, count, s, paint=lambda p: png())


def test_avatar_flow_choose_download_and_site_icon(logged_in):
    c = logged_in
    before = c.get("/favicon.png")
    assert before.status_code == 200 and before.headers["content-type"] == "image/png"
    assert "brand-avatar" not in c.get("/").text

    app.state.avatar_builder = _fake_builder
    try:
        r = c.post("/admin/avatars", data={"notes": "freundlich", "variant_count": "3", "csrf": c.csrf})
    finally:
        app.state.avatar_builder = None
    assert r.status_code == 303
    with SessionLocal() as db:
        a = db.query(AvatarSet).one()
        assert a.status == "ready", a.error
        names = amod.files(a)
    assert len(names) == 3
    page = c.get(f"/admin/avatars/{a.id}").text
    assert "Als Avatar verwenden" in page and "1080 px" in page

    # owner-only image and downloads in platform sizes
    img = c.get(f"/admin/avatars/{a.id}/img/{names[0]}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    dl = c.get(f"/admin/avatars/{a.id}/img/{names[0]}?size=400")
    assert "attachment" in dl.headers["content-disposition"]
    assert Image.open(io.BytesIO(dl.content)).size == (400, 400)
    assert c.get(f"/admin/avatars/{a.id}/img/{names[0]}?size=99").status_code == 404
    assert c.get(f"/admin/avatars/{a.id}/img/..%2F..%2Fsecret.png").status_code == 404

    # choosing a file that is not in the set is refused
    assert c.post(f"/admin/avatars/{a.id}/use", data={"name": "v9-xxxxxxxx.png", "csrf": c.csrf}).status_code == 404
    r = c.post(f"/admin/avatars/{a.id}/use", data={"name": names[1], "csrf": c.csrf})
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.get(AvatarSet, a.id).chosen == names[1]
    assert "Aktiv auf der Website" in c.get(f"/admin/avatars/{a.id}").text
    for path, size in (("/favicon.png", 32), ("/apple-touch-icon.png", 180), ("/avatar.png", 512),
                       ("/favicon-192.png", 192)):
        assert Image.open(io.BytesIO(c.get(path).content)).size == (size, size)
    assert c.get("/favicon.ico").headers["content-type"] == "image/png"
    home = c.get("/").text
    assert 'class="brand-avatar"' in home and "/favicon.png?v=" in home


def test_avatar_needs_login(client):
    assert client.post("/admin/avatars", data={}).status_code in (303, 401, 403)
    assert client.get("/admin/avatars/1/img/v1-abcdefgh.png").status_code in (303, 401, 403)


def test_avatar_respects_kill_switch(logged_in):
    c = logged_in
    c.post("/admin/stop", data={"csrf": c.csrf})
    assert c.post("/admin/avatars", data={"csrf": c.csrf}).status_code == 423
