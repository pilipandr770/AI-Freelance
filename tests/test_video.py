import io
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import Connection, Draft, DraftVideo, Publication
from app.platforms.base import PublishError
from app.platforms.meta import MetaProvider
from app.platforms.threads import ThreadsProvider
from tests.test_admin import _mock, connect_meta
from tests.test_orders import setting

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


def _upload(c, data=MP4, name="clip.mp4", text="Felix wacht auf."):
    return c.post("/admin/videos", data={"text": text, "csrf": c.csrf},
                  files={"file": (name, io.BytesIO(data), "video/mp4")})


def test_upload_makes_labelled_draft_and_serves_video_publicly(logged_in, tmp_path):
    with setting(data_dir=str(tmp_path)):
        r = _upload(logged_in)
        assert r.status_code == 303
        with SessionLocal() as db:
            v = db.query(DraftVideo).one()
            d = db.get(Draft, v.draft_id)
            assert d.ai_generated_media and d.created_by == "owner" and v.size_bytes == len(MP4)
        page = logged_in.get(r.headers["location"]).text
        assert f"https://felix.example/media/v{v.id}/{v.file}" in page and "KI-generiert" in page
        pub = logged_in.get(f"/media/v{v.id}/{v.file}")
        assert pub.status_code == 200 and pub.headers["content-type"] == "video/mp4" and pub.content == MP4
        assert logged_in.get(f"/media/v{v.id}/..%2Fx.mp4").status_code == 404
        assert logged_in.get(f"/media/v{v.id}/nope-nope-nope.mp4").status_code == 404


def test_upload_rejects_non_video_too_big_and_empty(logged_in, tmp_path):
    with setting(data_dir=str(tmp_path), video_max_mb=1):
        assert _upload(logged_in, data=b"<html>nope</html>" * 10).status_code == 400
        assert _upload(logged_in, data=MP4 + b"\x00" * (1024 * 1024 + 10)).status_code == 400
        assert _upload(logged_in, data=b"").status_code == 400
        assert _upload(logged_in, text="  ").status_code in (400, 422)
    with SessionLocal() as db:
        assert db.query(DraftVideo).count() == 0 and db.query(Draft).count() == 0
    assert not any(tmp_path.rglob("*.mp4"))


def test_upload_requires_login_and_csrf(client, logged_in, tmp_path):
    with setting(data_dir=str(tmp_path)):
        r = logged_in.post("/admin/videos", data={"text": "x", "csrf": "wrong"},
                           files={"file": ("a.mp4", io.BytesIO(MP4), "video/mp4")})
        assert r.status_code == 400
    from fastapi.testclient import TestClient
    from app.main import app
    anon = TestClient(app, follow_redirects=False)
    assert anon.get("/admin/videos").status_code in (302, 303, 401)


def test_publish_video_to_facebook_and_instagram(logged_in, tmp_path):
    calls = []
    connect_meta(logged_in, calls)
    with setting(data_dir=str(tmp_path)):
        r = _upload(logged_in)
        draft_id = int(r.headers["location"].rsplit("/", 1)[1])
        with SessionLocal() as db:
            fb = db.query(Connection).filter_by(platform="facebook").one()
            ig = db.query(Connection).filter_by(platform="instagram").one()
            v = db.query(DraftVideo).one()
            url = f"https://felix.example/media/v{v.id}/{v.file}"
        logged_in.post(f"/admin/drafts/{draft_id}/targets", data={"targets": [str(fb.id), str(ig.id)],
                                                                  "csrf": logged_in.csrf})
        logged_in.post(f"/admin/drafts/{draft_id}/approve", data={"csrf": logged_in.csrf})

        def handler(req):
            calls.append(req)
            path = req.url.path
            form = parse_qs(req.content.decode()) if req.content else {}
            if path.endswith("/p1/videos"):
                assert form["file_url"] == [url] and "KI-generiert" in form["description"][0]
                return httpx.Response(200, json={"id": "fbvideo1"})
            if path.endswith("/ig1/media"):
                assert form["media_type"] == ["REELS"] and form["video_url"] == [url]
                assert "KI-generiert" in form["caption"][0]
                return httpx.Response(200, json={"id": "reel1"})
            if req.method == "GET":
                return httpx.Response(200, json={"status_code": "FINISHED"})
            if path.endswith("/ig1/media_publish"):
                assert form["creation_id"] == ["reel1"]
                return httpx.Response(200, json={"id": "igreel1"})
            return httpx.Response(404, json={"error": {"message": "unexpected " + path}})

        _mock(handler)
        assert logged_in.post(f"/admin/drafts/{draft_id}/publish", data={"csrf": logged_in.csrf}).status_code == 303
    page = logged_in.get(f"/admin/drafts/{draft_id}").text
    assert "fbvideo1" in page and "igreel1" in page and "published" in page


def test_video_on_unsupported_platform_fails_clearly():
    from app.platforms.x import XProvider
    with pytest.raises(PublishError, match="noch nicht unterstützt"):
        XProvider(settings).publish_video("x", "1", "t", "text", "https://felix.example/media/v1/a.mp4")


def test_threads_video_container_then_publish():
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, parse_qs(req.content.decode()) if req.content else {}))
        if req.method == "GET":
            return httpx.Response(200, json={"status": "FINISHED"})
        if req.url.path.endswith("/threads_publish"):
            return httpx.Response(200, json={"id": "th1"})
        return httpx.Response(200, json={"id": "cont1"})

    p = ThreadsProvider(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    p.sleep = lambda s: None
    assert p.publish_video("threads", "u1", "tok", "Hallo", "https://felix.example/media/v1/a.mp4") == "th1"
    create = seen[0][2]
    assert create["media_type"] == ["VIDEO"] and create["video_url"] == ["https://felix.example/media/v1/a.mp4"]
    assert seen[-1][2]["creation_id"] == ["cont1"]


def test_instagram_reel_not_ready_raises_instead_of_publishing():
    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"status_code": "IN_PROGRESS"})
        return httpx.Response(200, json={"id": "reel1"})

    p = MetaProvider(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    p.sleep = lambda s: None
    with pytest.raises(PublishError, match="nicht bereit"):
        p.publish_video("instagram", "ig1", "tok", "x", "https://felix.example/media/v1/a.mp4")


def test_video_draft_never_targets_x_or_linkedin(logged_in, tmp_path):
    from app import security
    calls = []
    connect_meta(logged_in, calls)
    with SessionLocal() as db:
        db.add(Connection(platform="x", external_id="x1", display_name="@FelixKIagent",
                          access_token_enc=security.encrypt("tok")))
        db.commit()
    with setting(data_dir=str(tmp_path)):
        draft_id = int(_upload(logged_in).headers["location"].rsplit("/", 1)[1])
        with SessionLocal() as db:
            ids = {c.platform: c.id for c in db.query(Connection).all()}
            assert set(db.get(Draft, draft_id).targets.split(",")) == {str(ids["facebook"]), str(ids["instagram"])}
        logged_in.post(f"/admin/drafts/{draft_id}/targets",
                       data={"targets": [str(ids["x"]), str(ids["facebook"])], "csrf": logged_in.csrf})
        with SessionLocal() as db:
            assert db.get(Draft, draft_id).targets == str(ids["facebook"])
        assert "(kein Video)" in logged_in.get(f"/admin/drafts/{draft_id}").text
        # defensive: even a target saved earlier is skipped at publish time, without any call to X
        with SessionLocal() as db:
            db.get(Draft, draft_id).targets = f"{ids['x']},{ids['facebook']}"
            db.commit()
        logged_in.post(f"/admin/drafts/{draft_id}/approve", data={"csrf": logged_in.csrf})
        hosts = []

        def handler(req):
            hosts.append(req.url.host)
            return httpx.Response(200, json={"id": "fbvideo1"})

        _mock(handler)
        assert logged_in.post(f"/admin/drafts/{draft_id}/publish", data={"csrf": logged_in.csrf}).status_code == 303
    assert hosts and set(hosts) == {"graph.facebook.com"}
    with SessionLocal() as db:
        assert db.get(Draft, draft_id).status == "published"
        assert db.query(Publication).filter_by(draft_id=draft_id).count() == 1
