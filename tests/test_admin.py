import json
from urllib.parse import parse_qs, urlparse

import httpx
import pyotp

from app.config import settings
from app.main import app
from tests.conftest import PASSWORD, csrf_of


def test_admin_requires_login(client):
    r = client.get("/admin")
    assert r.status_code == 303 and r.headers["location"] == "/admin/login"


def test_password_alone_is_not_enough(client):
    token = csrf_of(client)
    client.post("/admin/login", data={"email": "owner@example.com", "password": PASSWORD, "csrf": token})
    r = client.post("/admin/2fa", data={"code": "000000", "csrf": token})
    assert "Code ungültig" in r.text
    assert client.get("/admin").status_code == 303


def test_lockout_after_failed_logins(client):
    token = csrf_of(client)
    for _ in range(5):
        client.post("/admin/login", data={"email": "owner@example.com", "password": "nope", "csrf": token})
    r = client.post("/admin/login", data={"email": "owner@example.com", "password": PASSWORD, "csrf": token})
    assert "Zu viele Versuche" in r.text


def test_csrf_required(logged_in):
    r = logged_in.post("/admin/stop", data={"csrf": "wrong"})
    assert r.status_code == 400


def _mock(handler):
    def factory(cls):
        return cls(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))
    app.state.provider_factory = factory


def meta_handler(calls):
    def handler(req: httpx.Request):
        calls.append(req)
        path = req.url.path
        if path.endswith("/oauth/access_token"):
            return httpx.Response(200, json={"access_token": "user-token"})
        if path.endswith("/me/accounts"):
            return httpx.Response(200, json={"data": [{"id": "p1", "name": "Felix KI", "access_token": "page-token",
                                                       "instagram_business_account": {"id": "ig1", "username": "felix.die.ki"}}]})
        if path.endswith("/p1/photos"):
            return httpx.Response(200, json={"id": "photo1", "post_id": "p1_photo"})
        if path.endswith("/p1/feed"):
            return httpx.Response(200, json={"id": "p1_post"})
        if path.endswith("/ig1/media"):
            return httpx.Response(200, json={"id": "container1"})
        if path.endswith("/ig1/media_publish"):
            return httpx.Response(200, json={"id": "igpost1"})
        return httpx.Response(404, json={"error": {"message": "unexpected " + path}})
    return handler


def connect_meta(c, calls):
    _mock(meta_handler(calls))
    r = c.get("/admin/connect/meta")
    loc = urlparse(r.headers["location"])
    q = parse_qs(loc.query)
    assert loc.netloc == "www.facebook.com"
    assert "instagram_content_publish" in q["scope"][0]
    assert q["redirect_uri"][0] == "https://felix.example/admin/oauth/meta/callback"
    r = c.get(f"/admin/oauth/meta/callback?code=abc&state={q['state'][0]}")
    assert r.headers["location"] == "/admin"


def test_oauth_state_is_checked(logged_in):
    _mock(meta_handler([]))
    logged_in.get("/admin/connect/meta")
    r = logged_in.get("/admin/oauth/meta/callback?code=abc&state=forged")
    assert r.status_code == 400


def test_full_flow_draft_approve_publish(logged_in):
    calls = []
    connect_meta(logged_in, calls)
    html = logged_in.get("/admin").text
    assert "Felix KI" in html and "@felix.die.ki" in html
    assert "page-token" not in html  # tokens never rendered

    from app.db import SessionLocal
    from app.models import Connection, Draft
    with SessionLocal() as db:
        fb = db.query(Connection).filter_by(platform="facebook").one()
        ig = db.query(Connection).filter_by(platform="instagram").one()
        assert "page-token" not in fb.access_token_enc  # encrypted at rest

    c = logged_in
    c.post("/admin/drafts", data={"text": "Hallo, ich bin Felix.", "image_url": "https://img.example/a.png",
                                  "ai_generated_media": "true", "targets": [str(fb.id), str(ig.id)], "csrf": c.csrf})
    with SessionLocal() as db:
        draft = db.query(Draft).one()

    # cannot publish before approval
    assert c.post(f"/admin/drafts/{draft.id}/publish", data={"csrf": c.csrf}).status_code == 400

    c.post(f"/admin/drafts/{draft.id}/approve", data={"csrf": c.csrf})

    # kill switch blocks publishing
    c.post("/admin/stop", data={"csrf": c.csrf})
    assert c.post(f"/admin/drafts/{draft.id}/publish", data={"csrf": c.csrf}).status_code == 423
    c.post("/admin/resume", data={"csrf": c.csrf})

    calls.clear()
    r = c.post(f"/admin/drafts/{draft.id}/publish", data={"csrf": c.csrf})
    assert r.status_code == 303
    page = c.get(f"/admin/drafts/{draft.id}").text
    assert "igpost1" in page and "p1_photo" in page and "published" in page
    ig_create = next(x for x in calls if x.url.path.endswith("/ig1/media"))
    assert "KI-generiert" in parse_qs(ig_create.content.decode())["caption"][0]

    log = c.get("/admin/log").text
    assert "draft_approved" in log and "published" in log


def test_instagram_without_image_fails_cleanly(logged_in):
    connect_meta(logged_in, [])
    from app.db import SessionLocal
    from app.models import Connection
    with SessionLocal() as db:
        ig = db.query(Connection).filter_by(platform="instagram").one()
    c = logged_in
    c.post("/admin/drafts", data={"text": "Nur Text", "targets": [str(ig.id)], "csrf": c.csrf})
    c.post("/admin/drafts/1/approve", data={"targets": [str(ig.id)], "targets_shown": "1", "csrf": c.csrf})
    c.post("/admin/drafts/1/publish", data={"csrf": c.csrf})
    page = c.get("/admin/drafts/1").text
    assert "Instagram braucht ein Bild" in page and "failed" in page


def test_x_pkce_and_publish(logged_in):
    calls = []

    def handler(req):
        calls.append(req)
        if req.url.path == "/2/oauth2/token":
            return httpx.Response(200, json={"access_token": "xa", "refresh_token": "xr", "expires_in": 7200,
                                             "scope": "tweet.read tweet.write users.read offline.access"})
        if req.url.path == "/2/users/me":
            return httpx.Response(200, json={"data": {"id": "99", "username": "felix_ki"}})
        if req.url.path == "/2/tweets":
            return httpx.Response(201, json={"data": {"id": "t1", "text": json.loads(req.content)["text"]}})
        return httpx.Response(404)

    _mock(handler)
    r = logged_in.get("/admin/connect/x")
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"] and "tweet.write" in q["scope"][0]
    logged_in.get(f"/admin/oauth/x/callback?code=c&state={q['state'][0]}")
    token_req = next(x for x in calls if x.url.path == "/2/oauth2/token")
    assert "code_verifier" in token_req.content.decode()

    c = logged_in
    c.post("/admin/drafts", data={"text": "Erster Post", "targets": ["1"], "csrf": c.csrf})
    c.post("/admin/drafts/1/approve", data={"csrf": c.csrf})
    c.post("/admin/drafts/1/publish", data={"csrf": c.csrf})
    assert "t1" in c.get("/admin/drafts/1").text


def test_agent_api_can_only_draft(client):
    assert client.post("/api/drafts", json={"text": "hi"}).status_code == 401
    r = client.post("/api/drafts", json={"text": "Vorschlag"}, headers={"Authorization": "Bearer agent-token"})
    assert r.status_code == 200 and r.json()["status"] == "draft"


def test_agent_blocked_by_kill_switch(logged_in):
    logged_in.post("/admin/stop", data={"csrf": logged_in.csrf})
    r = logged_in.post("/api/drafts", json={"text": "x"}, headers={"Authorization": "Bearer agent-token"})
    assert r.status_code == 423


def test_totp_helper():
    from app import security
    s = pyotp.random_base32()
    assert security.verify_totp(s, pyotp.TOTP(s).now())


def test_meta_falls_back_to_granted_pages(logged_in):
    calls = []
    base = meta_handler(calls)

    def handler(req):
        path = req.url.path
        if path.endswith("/me/accounts"):
            calls.append(req)
            return httpx.Response(200, json={"data": []})
        if path.endswith("/debug_token"):
            calls.append(req)
            return httpx.Response(200, json={"data": {"granular_scopes": [
                {"scope": "pages_show_list", "target_ids": ["p1"]},
                {"scope": "pages_manage_posts", "target_ids": ["p1"]}]}})
        if path.endswith("/p1"):
            calls.append(req)
            return httpx.Response(200, json={"id": "p1", "name": "Felix KI", "access_token": "page-token",
                                             "instagram_business_account": {"id": "ig1", "username": "felix.ki.agent"}})
        return base(req)
    _mock(handler)
    r = logged_in.get("/admin/connect/meta")
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    r = logged_in.get(f"/admin/oauth/meta/callback?code=abc&state={state}")
    assert r.headers["location"] == "/admin"
    page = logged_in.get("/admin").text
    assert "Felix KI" in page and "@felix.ki.agent" in page


def test_linkedin_connect_and_publish(logged_in):
    calls = []

    def handler(req):
        calls.append(req)
        if req.url.path == "/oauth/v2/accessToken":
            return httpx.Response(200, json={"access_token": "la", "expires_in": 5184000,
                                             "scope": "w_organization_social,r_organization_admin"})
        if req.url.path == "/rest/organizationAcls":
            return httpx.Response(200, json={"elements": [{"organization": "urn:li:organization:42",
                                                           "role": "ADMINISTRATOR", "state": "APPROVED"}]})
        if req.url.path == "/rest/organizations/42":
            return httpx.Response(200, json={"id": 42, "localizedName": "Felix KI"})
        if req.url.path == "/rest/posts":
            body = json.loads(req.content)
            assert body["author"] == "urn:li:organization:42" and body["commentary"] == "Hallo LinkedIn"
            assert req.headers["LinkedIn-Version"] and req.headers["X-Restli-Protocol-Version"] == "2.0.0"
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:7"})
        return httpx.Response(404)

    _mock(handler)
    r = logged_in.get("/admin/connect/linkedin")
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert "w_organization_social" in q["scope"][0]
    logged_in.get(f"/admin/oauth/linkedin/callback?code=c&state={q['state'][0]}")
    assert "Felix KI" in logged_in.get("/admin").text

    c = logged_in
    c.post("/admin/drafts", data={"text": "Hallo LinkedIn", "targets": ["1"], "csrf": c.csrf})
    c.post("/admin/drafts/1/approve", data={"csrf": c.csrf})
    c.post("/admin/drafts/1/publish", data={"csrf": c.csrf})
    assert "urn:li:share:7" in c.get("/admin/drafts/1").text


def test_x_token_refreshed_before_publish(logged_in):
    from datetime import datetime, timedelta, timezone
    from app.db import SessionLocal
    from app.models import Connection
    calls = []

    def handler(req):
        calls.append(req)
        if req.url.path == "/2/oauth2/token":
            body = req.content.decode()
            if "refresh_token" in body and "grant_type=refresh_token" in body:
                return httpx.Response(200, json={"access_token": "new-at", "refresh_token": "new-rt", "expires_in": 7200})
            return httpx.Response(200, json={"access_token": "xa", "refresh_token": "xr", "expires_in": 7200})
        if req.url.path == "/2/users/me":
            return httpx.Response(200, json={"data": {"id": "99", "username": "felix_ki"}})
        if req.url.path == "/2/tweets":
            assert req.headers["Authorization"] == "Bearer new-at"
            return httpx.Response(201, json={"data": {"id": "t2"}})
        return httpx.Response(404)

    _mock(handler)
    r = logged_in.get("/admin/connect/x")
    q = parse_qs(urlparse(r.headers["location"]).query)
    logged_in.get(f"/admin/oauth/x/callback?code=c&state={q['state'][0]}")
    with SessionLocal() as db:
        conn = db.query(Connection).one()
        conn.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    c = logged_in
    c.post("/admin/drafts", data={"text": "Nach Refresh", "targets": ["1"], "csrf": c.csrf})
    c.post("/admin/drafts/1/approve", data={"csrf": c.csrf})
    c.post("/admin/drafts/1/publish", data={"csrf": c.csrf})
    assert "t2" in c.get("/admin/drafts/1").text


def test_new_drafts_tick_facebook_instagram_threads(logged_in):
    from app import security
    from app.db import SessionLocal
    from app.models import Connection, Draft
    connect_meta(logged_in, [])
    with SessionLocal() as db:
        for p in ("threads", "x", "linkedin"):
            db.add(Connection(platform=p, external_id=p, display_name=p, access_token_enc=security.encrypt("tok")))
        db.commit()
        ids = {x.platform: str(x.id) for x in db.query(Connection).all()}
    c = logged_in
    page = c.get("/admin").text
    for p, i in ids.items():
        assert (f'name="targets" value="{i}" checked' in page) == (p in ("facebook", "instagram", "threads")), p
    ticked = [ids["facebook"], ids["instagram"], ids["threads"]]
    auth = {"Authorization": "Bearer agent-token"}
    c.post("/admin/drafts", data={"text": "Nur Text", "targets": ticked, "csrf": c.csrf})
    c.post("/admin/drafts", data={"text": "Mit Bild", "image_url": "https://e.example/a.jpg", "targets": ticked, "csrf": c.csrf})
    c.post("/api/drafts", json={"text": "Agent, nur Text"}, headers=auth)
    c.post("/api/drafts", json={"text": "Agent, Bild", "image_url": "https://e.example/a.jpg"}, headers=auth)
    c.post("/admin/drafts", data={"text": "Nichts angekreuzt", "csrf": c.csrf})
    with SessionLocal() as db:
        got = [set(d.targets.split(",")) - {""} for d in db.query(Draft).order_by(Draft.id)]
    no_ig = {ids["facebook"], ids["threads"]}
    assert got == [no_ig, set(ticked), no_ig, set(ticked), set()]
