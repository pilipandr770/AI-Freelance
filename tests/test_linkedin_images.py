import json

import httpx
import pytest

from app.config import settings
from app.platforms.base import PublishError
from app.platforms.linkedin import LinkedInProvider
from tests.test_carousel import png

ORG = "urn:li:organization:123"


def provider(calls, mime="image/png", upload_status=201):
    counter = iter(range(1, 50))

    def handler(req: httpx.Request):
        calls.append(req)
        if req.url.host == "img.example":
            return httpx.Response(200, content=png(), headers={"content-type": mime})
        if req.url.path.endswith("/images") and req.url.params.get("action") == "initializeUpload":
            n = next(counter)
            return httpx.Response(200, json={"value": {"uploadUrl": f"https://www.linkedin.com/dms-uploads/{n}",
                                                       "image": f"urn:li:image:{n}"}})
        if req.url.path.startswith("/dms-uploads/"):
            return httpx.Response(upload_status)
        if req.url.path.endswith("/posts"):
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:9"})
        return httpx.Response(404, json={"message": "unexpected " + req.url.path})
    return LinkedInProvider(settings, client=httpx.Client(transport=httpx.MockTransport(handler)))


def post_body(calls):
    return json.loads(next(c for c in calls if c.url.path.endswith("/posts")).content)


def test_text_only():
    calls = []
    assert provider(calls).publish("linkedin", ORG, "tok", "Hallo") == "urn:li:share:9"
    assert "content" not in post_body(calls)


def test_single_image_uses_media():
    calls = []
    provider(calls).publish_media("linkedin", ORG, "tok", "Hallo", ["https://img.example/a.png"])
    assert post_body(calls)["content"] == {"media": {"id": "urn:li:image:1"}}
    put = next(c for c in calls if c.method == "PUT")
    assert put.headers["authorization"] == "Bearer tok"


def test_carousel_uses_multi_image_and_caps_at_20():
    calls = []
    provider(calls).publish_media("linkedin", ORG, "tok", "Hallo", [f"https://img.example/{i}.png" for i in range(22)])
    images = post_body(calls)["content"]["multiImage"]["images"]
    assert len(images) == 20 and images[0] == {"id": "urn:li:image:1"}


@pytest.mark.parametrize("kwargs, url", [
    ({"mime": "image/webp"}, "https://img.example/a.webp"),
    ({}, "http://img.example/a.png"),
    ({"upload_status": 400}, "https://img.example/a.png"),
])
def test_bad_image_or_upload_means_no_post(kwargs, url):
    calls = []
    with pytest.raises(PublishError):
        provider(calls, **kwargs).publish("linkedin", ORG, "tok", "Hallo", url)
    assert not any(c.url.path.endswith("/posts") for c in calls)
