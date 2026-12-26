import hashlib
import hmac
import json
import re
import time
from contextlib import contextmanager

import httpx
import pytest

from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import SongOrder
from app.songs import generators, lyrics as ly, routes as sr

MP3 = b"ID3" + b"\x00" * 20_000
FORM = {"name": "Tina Test", "email": "tina@example.com", "occasion": "birthday", "language": "de", "style": "pop",
        "mood": "froehlich", "voice": "female", "q_person": "Anna", "q_age": "35", "q_loved_for": "Sie sagt immer: Das wird schon.",
        "q_hobby": "Kaffee und Berge", **{f"consent_{k}": "1" for k in sr.FORM_CONSENTS}}
PAY = {f"consent_{k}": "1" for k in sr.PAY_CONSENTS}


@contextmanager
def setting(**values):
    old = {k: getattr(settings, k) for k in values}
    for k, v in values.items():
        object.__setattr__(settings, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            object.__setattr__(settings, k, v)


@pytest.fixture
def env(monkeypatch):
    import shutil
    from pathlib import Path
    shutil.rmtree(Path(settings.data_dir) / sr.AUDIO_DIR, ignore_errors=True)  # order ids restart at 1 in every test
    sent = []
    app.state.stripe_http = httpx.Client(transport=httpx.MockTransport(
        lambda req: (sent.append(req), httpx.Response(200, json={"id": "cs_s1", "url": "https://checkout.stripe.com/c/pay/cs_s1"}))[1]))
    calls = []

    def fake_write(system, prompt, s, **kw):
        calls.append((system, prompt, kw))
        return "[Strophe 1]\nAnna, heute ist dein Tag\n[Refrain]\nHoch soll sie leben, Anna, Anna, Anna", {"api_cost_eur": 0.01}

    monkeypatch.setattr(sr.claude_run, "write_report", fake_write)
    with setting(songs_enabled=True, stripe_secret_key="rk_test", stripe_webhook_secret="whsec_test",
                 elevenlabs_api_key="xi-test", songs_provider="elevenlabs"):
        yield {"stripe": sent, "claude": calls}
    del app.state.stripe_http
    if hasattr(app.state, "songs_http"):
        del app.state.songs_http


def csrf(client, path="/lied") -> str:
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).text).group(1)


def order_it(client, **extra):
    return client.post("/lied", data={**FORM, **extra, "csrf": csrf(client)})


def last() -> SongOrder:
    with SessionLocal() as db:
        return db.query(SongOrder).order_by(SongOrder.id.desc()).first()


def eleven(status=200, content=MP3):
    seen = []
    app.state.songs_http = httpx.Client(transport=httpx.MockTransport(
        lambda req: (seen.append(req), httpx.Response(status, content=content, text="quota" if status >= 400 else None))[1]))
    return seen


def pay_event(client, order):
    event = {"type": "checkout.session.completed", "data": {"object": {
        "id": order.stripe_session_id, "payment_status": "paid", "amount_total": order.gross_cents,
        "payment_intent": "pi_1", "metadata": {"song_id": str(order.id)}}}}
    body, ts = json.dumps(event).encode(), int(time.time())
    sig = hmac.new(b"whsec_test", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return client.post("/stripe/webhook", content=body, headers={"stripe-signature": f"t={ts},v1={sig}"})


def to_checkout(client, text=None):
    o = last()
    data = {**PAY, "csrf": csrf(client, f"/lied/{o.token}")}
    if text is not None:
        data["text"] = text
    return client.post(f"/lied/{o.token}/bezahlen", data=data)


def test_closed_for_public_until_enabled(client):
    with setting(songs_enabled=False):
        assert "startet in Kürze" in client.get("/lied").text
        assert client.post("/lied", data={**FORM, "csrf": csrf(client, "/admin/login")}).status_code == 403


def test_form_shows_all_occasions_and_hints(client, env):
    html = client.get("/lied").text
    for label in ("Geburtstag", "Hochzeit oder Jahrestag", "Eigener Text", "Sie sagt immer", "Aussprache der Namen"):
        assert label in html


def test_lyrics_are_free_and_written_before_payment(client, env):
    r = order_it(client)
    assert r.status_code == 303 and r.headers["location"].startswith("/lied/")
    o = last()  # the background task has run
    assert o.status == "draft" and o.gross_cents == 1499 and "Strophe 1" in o.lyrics
    assert env["stripe"] == []  # nothing is charged yet
    prompt = env["claude"][0][1]
    assert "Anna" in prompt and "Das wird schon" in prompt and "German" in prompt
    assert env["claude"][0][2]["task"] == "songs"
    page = client.get(r.headers["location"]).text
    assert "Hoch soll sie leben" in page and "Zahlungspflichtig bestellen" in page


def test_missing_required_answer_or_consent(client, env):
    assert "Wofür lieben" in order_it(client, q_loved_for="").text
    assert "Pflicht-Häkchen" in client.post("/lied", data={**{k: v for k, v in FORM.items() if k != "consent_rechte"},
                                                          "csrf": csrf(client)}).text
    assert "Ungültige Auswahl" in order_it(client, style="death-metal-xxl").text
    assert last() is None


def test_rewrite_is_limited_and_keeps_hint(client, env):
    order_it(client)
    o = last()
    for _ in range(sr.MAX_REWRITES):
        client.post(f"/lied/{o.token}/neu", data={"csrf": csrf(client, f"/lied/{o.token}"), "hint": "lustiger"})
    assert last().rewrites == 3 and len(env["claude"]) == 4
    assert "lustiger" in env["claude"][1][1] and "Bisheriger Text" in env["claude"][1][1]
    client.post(f"/lied/{o.token}/neu", data={"csrf": csrf(client, f"/lied/{o.token}")})
    assert last().rewrites == 3 and len(env["claude"]) == 4


def test_refused_lyrics_end_without_payment(client, env, monkeypatch):
    monkeypatch.setattr(sr.claude_run, "write_report", lambda *a, **k: ("ABGELEHNT: beleidigende Angaben", {}))
    order_it(client)
    o = last()
    assert o.status == "rejected" and "beleidigende" in o.owner_note
    assert "beleidigende" in client.get(f"/lied/{o.token}").text


def test_own_text_skips_claude(client, env):
    own = "[Strophe 1]\n" + "Das ist mein eigener Text für dich\n" * 3
    r = client.post("/lied", data={"name": "Tina", "email": "t@example.com", "occasion": "own", "language": "en", "style": "rock",
                                   "mood": "lustig", "voice": "male", "q_own_text": own,
                                   **{f"consent_{k}": "1" for k in sr.FORM_CONSENTS}, "csrf": csrf(client)})
    assert r.status_code == 303 and env["claude"] == []
    assert last().status == "draft" and last().lyrics == own.strip()
    assert "Der eigene Text ist zu kurz" in client.post("/lied", data={
        "name": "T", "email": "t@example.com", "occasion": "own", "language": "en", "style": "rock", "mood": "lustig",
        "voice": "male", "q_own_text": "kurz", **{f"consent_{k}": "1" for k in sr.FORM_CONSENTS}, "csrf": csrf(client)}).text


def test_pay_needs_consents_and_saves_edited_text(client, env):
    order_it(client)
    o = last()
    r = client.post(f"/lied/{o.token}/bezahlen", data={"csrf": csrf(client, f"/lied/{o.token}")})
    assert r.headers["location"] == f"/lied/{o.token}" and last().status == "draft"
    edited = "[Refrain]\n" + "Mein geänderter Text, laut und stolz\n" * 3
    r = to_checkout(client, edited)
    assert r.status_code == 303 and r.headers["location"].startswith("https://checkout.stripe.com/")
    assert last().status == "new" and last().lyrics == edited.strip()
    body = env["stripe"][0].content.decode()
    assert "song_id" in body and "1499" in body


def test_payment_generates_song_and_waits_for_owner(client, env):
    seen = eleven()
    order_it(client)
    to_checkout(client)
    assert pay_event(client, last()).status_code == 200
    o = last()
    assert o.status == "review" and o.has_audio and o.provider == "elevenlabs"
    req = seen[0]
    assert req.headers["xi-api-key"] == "xi-test"
    body = json.loads(req.content)
    assert body["model_id"] == "music_v2_5" and body["music_length_ms"] == settings.songs_seconds * 1000
    assert "Hoch soll sie leben" in body["prompt"] and "German" in body["prompt"] and "female" in body["prompt"]
    assert client.get(f"/lied/{o.token}/lied.mp3").status_code == 404  # not before delivery
    pay_event(client, o)  # a second webhook does nothing
    assert len(seen) == 1


def test_owner_listens_then_delivers(client, env, logged_in):
    eleven()
    order_it(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    admin = logged_in
    assert admin.get(f"/admin/songs/{o.id}/lied.mp3").content == MP3
    assert admin.post(f"/admin/songs/{o.id}/deliver", data={"csrf": admin.csrf}).status_code == 303
    assert last().status == "delivered"
    r = client.get(f"/lied/{o.token}/lied.mp3")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content == MP3
    assert "<audio" in client.get(f"/lied/{o.token}").text


def test_auto_deliver_flag(client, env):
    eleven()
    with setting(songs_auto_deliver=True):
        order_it(client)
        to_checkout(client)
        pay_event(client, last())
    assert last().status == "delivered"


def test_provider_error_goes_to_owner_and_can_be_rerun(client, env, logged_in):
    eleven(status=429)
    order_it(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    assert o.status == "failed" and "429" in o.error and not o.has_audio
    eleven()
    logged_in.post(f"/admin/songs/{o.id}/rerun", data={"csrf": logged_in.csrf})
    assert last().status == "review" and last().has_audio


def test_wrong_amount_is_ignored(client, env):
    order_it(client)
    to_checkout(client)
    o = last()
    event = {"type": "checkout.session.completed", "data": {"object": {
        "id": o.stripe_session_id, "payment_status": "paid", "amount_total": 1, "metadata": {"song_id": str(o.id)}}}}
    body, ts = json.dumps(event).encode(), int(time.time())
    sig = hmac.new(b"whsec_test", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    client.post("/stripe/webhook", content=body, headers={"stripe-signature": f"t={ts},v1={sig}"})
    assert last().status == "new"


def test_generator_is_replaceable(client, env, monkeypatch):
    class Fake(generators.MusicGenerator):
        name = "fake"

        def configured(self, s):
            return True

        def render(self, s, *, lyrics, style_prompt, seconds, client=None):
            return MP3

    monkeypatch.setitem(generators.PROVIDERS, "fake", Fake)
    with setting(songs_provider="fake", elevenlabs_api_key=""):
        order_it(client)
        to_checkout(client)
        pay_event(client, last())
    assert last().status == "review" and last().provider == "fake"
    with setting(songs_provider="nope"):
        with pytest.raises(generators.MusicError):
            generators.get(settings)


def test_reject_and_erase(client, env, logged_in):
    eleven()
    order_it(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    admin = logged_in
    admin.post(f"/admin/songs/{o.id}/reject", data={"csrf": admin.csrf, "note": "Klang unbrauchbar"})
    assert last().status == "rejected" and "Stripe" in admin.get(f"/admin/songs/{o.id}").text
    assert admin.post(f"/admin/songs/{o.id}/deliver", data={"csrf": admin.csrf}).status_code == 400
    admin.post(f"/admin/songs/{o.id}/erase", data={"csrf": admin.csrf})
    o = last()
    assert o.erased_at and o.lyrics == "" and o.customer_email == "" and not sr.audio_path(o.id).exists()


def test_music_style_has_no_artist_names():
    text = " ".join(v[1] for v in ly.STYLES.values()).lower()
    assert not any(n in text for n in ("beatles", "taylor", "helene", "eminem"))


def test_offer_is_installed_and_listed(client):
    from app import offers
    assert "songs" in [o["key"] for o in offers.installed()]
    assert "Lied" in client.get("/").text


# ---------------------------------------------------------------- video package

def png() -> bytes:
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (400, 300), "red").save(out, "PNG")
    return out.getvalue()


def video_order(client, n=3, **extra):
    data = {**FORM, "package": "video", "photo_sign": "Tina Test", **{f"consent_{k}": "1" for k in sr.PHOTO_CONSENTS}, **extra,
            "csrf": csrf(client)}
    files = [("photos", (f"p{i}.png", png(), "image/png")) for i in range(n)]
    return client.post("/lied", data=data, files=files)


@pytest.fixture
def fake_video(monkeypatch):
    built = []

    def build(photos, audio, out, **kw):
        built.append((list(photos), audio, kw))
        out.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100)

    monkeypatch.setattr(sr.clip, "build", build)
    return built


def test_video_needs_photos_consents_and_signature(client, env):
    assert "Fotos hochladen" in video_order(client, n=1).text
    assert "Bestätigungen zu den Fotos" in video_order(client, photo_sign="").text
    assert "Bestätigungen zu den Fotos" in client.post("/lied", data={**FORM, "package": "video", "photo_sign": "Tina Test",
                                                                    "csrf": csrf(client)}).text
    assert "kein gültiges Bild" in client.post("/lied", data={
        **FORM, "package": "video", "photo_sign": "Tina Test", **{f"consent_{k}": "1" for k in sr.PHOTO_CONSENTS},
        "csrf": csrf(client)}, files=[("photos", (f"p{i}.png", b"not an image", "image/png")) for i in range(3)]).text
    assert last() is None


def test_video_order_stores_signature_price_and_photos(client, env):
    r = video_order(client)
    assert r.status_code == 303
    o = last()
    assert o.want_video and o.gross_cents == 2499 and o.photo_count == 3 and o.photo_consent_name == "Tina Test"
    assert o.photo_consent_at is not None and "bildrechte" in o.consents
    assert len(list(sr.photo_dir(o.id).glob("*.webp"))) == 3
    to_checkout(client)
    assert "unit_amount" in env["stripe"][0].content.decode() and "2499" in env["stripe"][0].content.decode()
    assert "mit Video" in __import__("urllib.parse").parse.unquote_plus(env["stripe"][0].content.decode())


def test_video_is_built_after_payment_and_photos_go_on_delivery(client, env, fake_video, logged_in):
    eleven()
    video_order(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    assert o.status == "review" and o.has_audio and o.has_video
    photos, audio, kw = fake_video[0]
    assert len(photos) == 3 and audio == sr.audio_path(o.id) and kw["show_lyrics"] is False and kw["title"] == "Anna"
    admin = logged_in
    assert admin.get(f"/admin/songs/{o.id}/foto/1").status_code == 200
    assert "Tina Test" in admin.get(f"/admin/songs/{o.id}").text
    assert client.get(f"/lied/{o.token}/video.mp4").status_code == 404  # not before delivery
    admin.post(f"/admin/songs/{o.id}/deliver", data={"csrf": admin.csrf})
    assert last().status == "delivered" and not sr.photo_dir(o.id).exists()
    r = client.get(f"/lied/{o.token}/video.mp4")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert "<video" in client.get(f"/lied/{o.token}").text


def test_video_failure_keeps_the_song_and_blocks_delivery(client, env, monkeypatch, logged_in):
    eleven()

    def boom(*a, **k):
        raise sr.clip.ClipError("ffmpeg ist nicht installiert")

    monkeypatch.setattr(sr.clip, "build", boom)
    video_order(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    assert o.status == "review" and o.has_audio and not o.has_video and "ffmpeg" in o.error
    assert logged_in.post(f"/admin/songs/{o.id}/deliver", data={"csrf": logged_in.csrf}).status_code == 400
    monkeypatch.setattr(sr.clip, "build", lambda p, a, out, **k: out.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 50))
    logged_in.post(f"/admin/songs/{o.id}/video-neu", data={"csrf": logged_in.csrf})
    assert last().has_video and last().error == ""


def test_erase_removes_photos_video_and_signature(client, env, fake_video, logged_in):
    eleven()
    video_order(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    logged_in.post(f"/admin/songs/{o.id}/reject", data={"csrf": logged_in.csrf, "note": "x"})
    logged_in.post(f"/admin/songs/{o.id}/erase", data={"csrf": logged_in.csrf})
    o = last()
    assert not sr.photo_dir(o.id).exists() and not sr.video_path(o.id).exists() and o.photo_consent_name == ""


def test_clip_plan_and_cards():
    from app.songs import clip
    cards = clip.lyric_cards("[Strophe 1]\nA\nB\nC\n[Refrain]\nD")
    assert cards == ["A\nB", "C\nD"]
    steps = clip.plan(60, 3, [])
    assert [s[0] for s in steps] == [None, 0, 1, 2, None] and abs(sum(s[2] for s in steps) - 60) < 0.01
    with_lyrics = clip.plan(60, 2, cards)
    assert [s[0] for s in with_lyrics if s[0] is not None] == [0, 1]


def test_clip_really_builds_a_video(tmp_path):
    import shutil
    import subprocess
    from PIL import Image
    from app.songs import clip
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg fehlt")
    audio = tmp_path / "a.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=9", str(audio)], check=True)
    photos = []
    for i in range(2):
        p = tmp_path / f"{i}.webp"
        Image.new("RGB", (800, 600), "blue").save(p)
        photos.append(p)
    out = tmp_path / "v.mp4"
    clip.build(photos, audio, out, title="Anna", subtitle="Ein Lied von Felix", lyrics="[A]\nHallo Welt\nПривет мир", show_lyrics=True)
    assert out.stat().st_size > 5000 and abs(clip.audio_seconds(out) - 9) < 1


# ---------------------------------------------------------------- limits and comic singer

def test_free_texts_are_limited_per_visitor(client, env):
    for i in range(sr.MAX_PER_IP_HOUR):
        assert order_it(client, email=f"a{i}@example.com").status_code == 303
    r = order_it(client, email="b@example.com")
    assert r.status_code == 429 and len(env["claude"]) == sr.MAX_PER_IP_HOUR  # no further Claude call


def test_free_texts_are_limited_per_email(client, env):
    for _ in range(sr.MAX_PER_EMAIL_DAY):
        with SessionLocal() as db:
            db.add(SongOrder(token=secrets_token(), customer_name="x", customer_email="same@example.com", ip_hash="other"))
            db.commit()
    assert order_it(client, email="same@example.com").status_code == 429


def secrets_token():
    import secrets
    return secrets.token_urlsafe(8)


def hero_order(client, **extra):
    data = {**FORM, "package": "video", "photo_sign": "Tina Test", "singer": "hero",
            **{f"consent_{k}": "1" for k in sr.PHOTO_CONSENTS}, "consent_figur": "1", **extra, "csrf": csrf(client)}
    files = [("photos", (f"p{i}.png", png(), "image/png")) for i in range(3)] + [("singer_photo", ("s.png", png(), "image/png"))]
    return client.post("/lied", data=data, files=files)


def test_hero_needs_photo_and_consent(client, env):
    assert "Sänger-Foto" in video_order(client, singer="hero").text
    assert "Sänger-Foto" in hero_order(client, consent_figur="").text
    assert last() is None


def test_hero_is_drawn_only_after_payment_and_photo_deleted(client, env, fake_video, monkeypatch):
    eleven()
    calls = []

    def draw(prompt, s, **kw):
        calls.append((prompt, kw))
        return png()

    monkeypatch.setattr(sr.gemini, "generate_image", draw)
    assert hero_order(client).status_code == 303
    o = last()
    assert o.singer == "hero" and "figur" in o.consents and calls == []  # nothing goes to Google before payment
    assert (sr.photo_dir(o.id) / "singer.webp").is_file()
    to_checkout(client)
    pay_event(client, last())
    o = last()
    assert len(calls) == 1 and "never like a photo" in calls[0][0] and calls[0][1]["reference"]
    assert o.has_video and o.error == "" and sr.hero_path(o.id).is_file()
    assert not (sr.photo_dir(o.id) / "singer.webp").exists()  # the photo is gone as soon as the figure exists
    assert fake_video[0][2]["hero"] == sr.hero_path(o.id) and len(fake_video[0][0]) == 3


def test_hero_failure_falls_back_to_felix_and_tells_owner(client, env, fake_video, monkeypatch, logged_in):
    eleven()

    def boom(*a, **k):
        raise sr.gemini.ImageError("Gemini HTTP 400: blockiert")

    monkeypatch.setattr(sr.gemini, "generate_image", boom)
    hero_order(client)
    to_checkout(client)
    pay_event(client, last())
    o = last()
    assert o.has_video and "Figur: Gemini HTTP 400" in o.error and fake_video[0][2]["hero"] is None
    assert "Comic-Figur nach Foto" in logged_in.get(f"/admin/songs/{o.id}").text


def test_privacy_text_names_google_for_the_figure(client):
    assert "Google LLC" in client.get("/datenschutz").text and "Sänger-Foto" in client.get("/datenschutz").text


def test_videos_are_built_one_at_a_time(tmp_path, monkeypatch):
    import threading
    import time
    from app.songs import clip
    running, peak = [0], [0]

    def slow(*a, **k):
        running[0] += 1
        peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        running[0] -= 1

    monkeypatch.setattr(clip, "_build", slow)
    threads = [threading.Thread(target=clip.build, args=([], tmp_path / "a", tmp_path / "o"), kwargs={"title": "t", "subtitle": "s"})
               for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert peak[0] == 1


def test_owner_can_test_while_public_is_closed_and_sees_usage(client, env, logged_in):
    eleven()
    with setting(songs_enabled=False):
        admin = logged_in  # logged in as owner: form and order work although the sale is closed, no payment needed
        assert "Ihr persönliches Lied" in admin.get("/lied").text and "startet in Kürze" not in admin.get("/lied").text
        assert admin.post("/lied", data={**FORM, "csrf": csrf(admin)}).status_code == 303
        o = last()
        assert admin.post(f"/admin/songs/{o.id}/mark-paid", data={"csrf": admin.csrf}).status_code == 303
    assert last().status == "review"
    assert "2.0 von 17 Minuten" in logged_in.get("/admin/songs").text  # 120 s of music generated
