"""Threads API (separate Threads app id/secret inside the Meta app).

Docs: https://developers.facebook.com/documentation/threads/get-started/get-access-tokens-and-permissions
"""
from urllib.parse import urlencode

from .base import ConnectionData, Provider, PublishError, check
from .meta import parse_expiry

SCOPES = ["threads_basic", "threads_content_publish"]
API = "https://graph.threads.com"
VERSION = "v1.0"


class ThreadsProvider(Provider):
    key = "threads"
    label = "Threads"

    def configured(self) -> bool:
        return bool(self.s.threads_app_id and self.s.threads_app_secret)

    def authorize_url(self, state: str, code_verifier: str) -> str:
        q = {
            "client_id": self.s.threads_app_id,
            "redirect_uri": self.redirect_uri,
            "scope": ",".join(SCOPES),
            "response_type": "code",
            "state": state,
        }
        return f"https://threads.com/oauth/authorize?{urlencode(q)}"

    def exchange(self, code: str, code_verifier: str) -> list[ConnectionData]:
        code = code.removesuffix("#_")
        short = check(self.http.post(f"{API}/oauth/access_token", data={
            "client_id": self.s.threads_app_id,
            "client_secret": self.s.threads_app_secret,
            "grant_type": "authorization_code",
            "redirect_uri": self.redirect_uri,
            "code": code,
        }))
        long = check(self.http.get(f"{API}/access_token", params={
            "grant_type": "th_exchange_token",
            "client_secret": self.s.threads_app_secret,
            "access_token": short["access_token"],
        }))
        token = long["access_token"]
        me = check(self.http.get(f"{API}/{VERSION}/me", params={"fields": "id,username", "access_token": token}))
        return [ConnectionData("threads", str(me["id"]), "@" + me.get("username", ""), token,
                               expires_at=parse_expiry(long.get("expires_in")), scopes=SCOPES)]

    def publish(self, platform: str, external_id: str, token: str, text: str, image_url: str = "") -> str:
        payload = {"access_token": token, "text": text, "media_type": "IMAGE" if image_url else "TEXT"}
        if image_url:
            payload["image_url"] = image_url
        container = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads", data=payload), PublishError)
        data = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads_publish",
                                    data={"creation_id": container["id"], "access_token": token}), PublishError)
        return data["id"]

    def publish_carousel(self, platform: str, external_id: str, token: str, text: str, image_urls: list[str]) -> str:
        children = []
        for u in image_urls[:20]:
            item = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads", data={
                "media_type": "IMAGE", "image_url": u, "is_carousel_item": "true", "access_token": token}),
                PublishError)
            children.append(item["id"])
        for cid in children:
            self.wait_ready(f"{API}/{VERSION}/{cid}", {"fields": "status", "access_token": token}, "status")
        container = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads", data={
            "media_type": "CAROUSEL", "children": ",".join(children), "text": text, "access_token": token}),
            PublishError)
        self.wait_ready(f"{API}/{VERSION}/{container['id']}", {"fields": "status", "access_token": token}, "status")
        data = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads_publish",
                                    data={"creation_id": container["id"], "access_token": token}), PublishError)
        return data["id"]
