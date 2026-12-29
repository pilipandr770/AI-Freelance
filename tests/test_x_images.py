import json

import httpx
import pytest

from app.config import settings
from app.platforms.base import PublishError
from app.platforms.x import XProvider
from tests.test_carousel import png


def provider(handler):
    return XProvider(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))


def handler_for(calls, image_mime="image/png", image=None, upload_ids=("m1", "m2", "m3", "m4", "m5")):
    ids = iter(upload_ids)

    def handler(req: httpx.Request):
        calls.append(req)
        if req.url.host == "img.example":
            return httpx.Response(200, content=image if image is not None else png(), headers={"content-type": image_mime})
        if req.url.path.endswith("/media/upload"):
            return httpx.Response(200, json={"data": {"id": next(ids)}})
        if req.url.path.endswith("/tweets"):
            return httpx.Response(201, json={"data": {"id": "t1"}})
        return httpx.Response(404, json={"detail": "unexpected " + req.url.path})
    return handler


def tweet_body(calls):
    return json.loads(next(c for c in calls if c.url.path.endswith("/tweets")).content)


def test_text_only_post_has_no_media():
    calls = []
    assert provider(handler_for(calls)).publish("x", "u1", "tok", "Hallo") == "t1"
    assert tweet_body(calls) == {"text": "Hallo"}


def test_single_image_is_uploaded_and_attached():
    calls = []
    p = provider(handler_for(calls))
    assert p.publish_media("x", "u1", "tok", "Hallo", ["https://img.example/a.png"]) == "t1"
    assert tweet_body(calls) == {"text": "Hallo", "media": {"media_ids": ["m1"]}}
    assert any(c.url.path.endswith("/media/upload") for c in calls)


def test_carousel_posts_first_four_images_only():
    calls = []
    p = provider(handler_for(calls))
    p.publish_media("x", "u1", "tok", "Hallo", [f"https://img.example/{i}.png" for i in range(6)])
    assert tweet_body(calls)["media"]["media_ids"] == ["m1", "m2", "m3", "m4"]


@pytest.mark.parametrize("kwargs, url", [
    ({"image_mime": "text/html"}, "https://img.example/a.png"),
    ({"image": b"x" * (5 * 1024 * 1024 + 1)}, "https://img.example/a.png"),
    ({}, "http://img.example/a.png"),
])
def test_bad_images_are_refused_before_posting(kwargs, url):
    calls = []
    with pytest.raises(PublishError):
        provider(handler_for(calls, **kwargs)).publish("x", "u1", "tok", "Hallo", url)
    assert not any(c.url.path.endswith("/tweets") for c in calls)


def test_missing_media_id_is_an_error():
    def handler(req):
        if req.url.host == "img.example":
            return httpx.Response(200, content=png(), headers={"content-type": "image/png"})
        return httpx.Response(200, json={})
    with pytest.raises(PublishError):
        provider(handler).publish("x", "u1", "tok", "Hallo", "https://img.example/a.png")


def test_fit_x_shortens_but_keeps_link_and_ai_label():
    from app.platforms.base import AI_LABEL, fit_x, x_weight
    long = ("Felix erklärt heute, wie ein kleiner Laden mit KI Zeit spart. " * 8).strip()
    text = f"{long} https://felix.andrii-it.de/horoskop\n\n{AI_LABEL}"
    out = fit_x(text)
    assert x_weight(out) <= 280 and "…" in out
    assert "https://felix.andrii-it.de/horoskop" in out and out.endswith(AI_LABEL)
    assert fit_x("Kurz und gut 🎆") == "Kurz und gut 🎆"
    emoji = fit_x("🎆" * 200)
    assert x_weight(emoji) <= 280
    assert x_weight(fit_x("Wort " * 100)) <= 280


def test_check_error_carries_meta_codes_for_diagnosis():
    import httpx
    from app.platforms.base import PublishError, check
    resp = httpx.Response(403, json={"error": {"message": "Application request limit reached", "code": 4,
                                               "error_subcode": 2207051, "fbtrace_id": "AbC"}})
    try:
        check(resp, PublishError)
    except PublishError as exc:
        assert "Application request limit reached [code 4, error_subcode 2207051, fbtrace_id AbC]" in str(exc)
    else:
        raise AssertionError("no error")
