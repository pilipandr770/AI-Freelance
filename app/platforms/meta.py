"""Facebook Pages + Instagram professional accounts via Facebook Login for Business.

Docs: https://developers.facebook.com/documentation/instagram-platform/content-publishing
Only the permissions shown in the review screencast are requested, plus pages_manage_metadata for setting
the Page profile picture (owner-approved avatar). For people with a role in the Meta app it works with Standard
Access; a public app review would need a new screencast.
"""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from .base import ConnectionData, OAuthError, Provider, PublishError, check

SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
    "pages_manage_metadata",  # set the Page profile picture (avatar), subscribe the Page to webhooks
    "pages_messaging",  # answer Messenger messages sent to the Page (inbox; Felix never writes first)
    "pages_read_user_content",  # read comments on the Page's posts (inbox)
    "pages_manage_engagement",  # reply to comments on the Page's posts (inbox)
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_messages",  # answer Instagram direct messages (inbox)
    "instagram_manage_comments",  # reply to comments on Felix's Instagram posts (inbox)
    "business_management",
]


class MetaProvider(Provider):
    key = "meta"
    label = "Facebook-Seite & Instagram"

    @property
    def graph(self) -> str:
        return f"https://graph.facebook.com/{self.s.meta_graph_version}"

    def configured(self) -> bool:
        return bool(self.s.meta_app_id and self.s.meta_app_secret)

    def authorize_url(self, state: str, code_verifier: str) -> str:
        q = {
            "client_id": self.s.meta_app_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "response_type": "code",
            "scope": ",".join(SCOPES),
        }
        return f"https://www.facebook.com/{self.s.meta_graph_version}/dialog/oauth?{urlencode(q)}"

    def exchange(self, code: str, code_verifier: str) -> list[ConnectionData]:
        short = check(self.http.get(f"{self.graph}/oauth/access_token", params={
            "client_id": self.s.meta_app_id,
            "client_secret": self.s.meta_app_secret,
            "redirect_uri": self.redirect_uri,
            "code": code,
        }))
        long = check(self.http.get(f"{self.graph}/oauth/access_token", params={
            "grant_type": "fb_exchange_token",
            "client_id": self.s.meta_app_id,
            "client_secret": self.s.meta_app_secret,
            "fb_exchange_token": short["access_token"],
        }))
        user_token = long["access_token"]
        fields = "id,name,access_token,instagram_business_account{id,username}"
        pages = check(self.http.get(f"{self.graph}/me/accounts", params={
            "fields": fields, "access_token": user_token,
        })).get("data", [])
        if not pages:
            # Facebook Login for Business can grant a Page that /me/accounts does not list
            # (e.g. access through a business portfolio). The granted Page IDs are in the
            # token's granular scopes; read each Page directly.
            pages = [check(self.http.get(f"{self.graph}/{page_id}", params={
                "fields": fields, "access_token": user_token,
            })) for page_id in self._granted_page_ids(user_token)]
        result: list[ConnectionData] = []
        for page in pages:
            if not page.get("access_token"):
                continue
            # Page tokens obtained from a long-lived user token do not expire.
            result.append(ConnectionData("facebook", page["id"], page.get("name", ""), page["access_token"],
                                         scopes=SCOPES))
            ig = page.get("instagram_business_account")
            if ig:
                result.append(ConnectionData("instagram", ig["id"], "@" + ig.get("username", ig["id"]),
                                             page["access_token"], scopes=SCOPES))
        if not result:
            raise OAuthError("Keine Facebook-Seite freigegeben. Bitte bei der Anmeldung eine Seite auswählen.")
        return result

    def _granted_page_ids(self, user_token: str) -> list[str]:
        info = check(self.http.get(f"{self.graph}/debug_token", params={
            "input_token": user_token,
            "access_token": f"{self.s.meta_app_id}|{self.s.meta_app_secret}",
        })).get("data", {})
        ids: list[str] = []
        for grant in info.get("granular_scopes", []):
            if grant.get("scope") in ("pages_show_list", "pages_manage_posts", "pages_read_engagement"):
                for target in grant.get("target_ids", []):
                    if target not in ids:
                        ids.append(target)
        return ids

    def publish(self, platform: str, external_id: str, token: str, text: str, image_url: str = "") -> str:
        if platform == "facebook":
            if image_url:
                data = check(self.http.post(f"{self.graph}/{external_id}/photos",
                                            data={"url": image_url, "caption": text, "access_token": token}),
                             PublishError)
                return data.get("post_id") or data["id"]
            data = check(self.http.post(f"{self.graph}/{external_id}/feed",
                                        data={"message": text, "access_token": token}), PublishError)
            return data["id"]
        if platform == "instagram":
            if not image_url:
                raise PublishError("Instagram braucht ein Bild (öffentliche Bild-URL).")
            container = check(self.http.post(f"{self.graph}/{external_id}/media",
                                             data={"image_url": image_url, "caption": text, "access_token": token}),
                              PublishError)
            data = check(self.http.post(f"{self.graph}/{external_id}/media_publish",
                                        data={"creation_id": container["id"], "access_token": token}),
                         PublishError)
            return data["id"]
        raise PublishError(f"Unbekannte Plattform {platform}")

    def set_profile_picture(self, platform: str, external_id: str, token: str, image_url: str) -> str:
        """Facebook page profile picture (POST /{page-id}/picture with a public image URL). Instagram has no API."""
        if platform != "facebook":
            raise PublishError("Profilbild per API nur für die Facebook-Seite möglich.")
        data = check(self.http.post(f"{self.graph}/{external_id}/picture",
                                    data={"picture": image_url, "access_token": token}), PublishError)
        return str(data.get("id") or data.get("success") or "ok")

    def publish_carousel(self, platform: str, external_id: str, token: str, text: str, image_urls: list[str]) -> str:
        image_urls = image_urls[:10]
        if platform == "facebook":
            # multi-photo post: upload unpublished photos, then attach them to one feed post
            ids = [check(self.http.post(f"{self.graph}/{external_id}/photos",
                                        data={"url": u, "published": "false", "access_token": token}),
                         PublishError)["id"] for u in image_urls]
            data = check(self.http.post(f"{self.graph}/{external_id}/feed", data={
                "message": text, "access_token": token,
                "attached_media": json.dumps([{"media_fbid": i} for i in ids])}), PublishError)
            return data["id"]
        if platform == "instagram":
            children = []
            for n, u in enumerate(image_urls, 1):
                try:
                    item = check(self.http.post(f"{self.graph}/{external_id}/media", data={
                        "image_url": u, "is_carousel_item": "true", "access_token": token}), PublishError)
                except PublishError as exc:
                    raise PublishError(f"Folie {n} von {len(image_urls)}: {exc}") from None
                children.append(item["id"])
            for cid in children:
                self.wait_ready(f"{self.graph}/{cid}", {"fields": "status_code", "access_token": token}, "status_code")
            container = check(self.http.post(f"{self.graph}/{external_id}/media", data={
                "media_type": "CAROUSEL", "children": ",".join(children), "caption": text,
                "access_token": token}), PublishError)
            self.wait_ready(f"{self.graph}/{container['id']}", {"fields": "status_code", "access_token": token},
                            "status_code")
            data = check(self.http.post(f"{self.graph}/{external_id}/media_publish",
                                        data={"creation_id": container["id"], "access_token": token}), PublishError)
            return data["id"]
        raise PublishError(f"Unbekannte Plattform {platform}")

    def publish_video(self, platform: str, external_id: str, token: str, text: str, video_url: str) -> str:
        if platform == "facebook":
            data = check(self.http.post(f"{self.graph}/{external_id}/videos", data={
                "file_url": video_url, "description": text, "access_token": token}), PublishError)
            return str(data["id"])
        if platform == "instagram":
            container = check(self.http.post(f"{self.graph}/{external_id}/media", data={
                "media_type": "REELS", "video_url": video_url, "caption": text, "share_to_feed": "true",
                "access_token": token}), PublishError)
            self.wait_ready(f"{self.graph}/{container['id']}", {"fields": "status_code", "access_token": token},
                            "status_code", tries=VIDEO_TRIES)
            data = check(self.http.post(f"{self.graph}/{external_id}/media_publish",
                                        data={"creation_id": container["id"], "access_token": token}), PublishError)
            return data["id"]
        raise PublishError(f"Unbekannte Plattform {platform}")

    # ---- inbox: answers to incoming messages and comments only; there is no method to start a conversation

    def send_reply(self, platform: str, kind: str, token: str, target_id: str, text: str) -> str:
        """target_id: the sender's page/Instagram-scoped id for a DM, the comment id for a comment."""
        if kind == "dm" and platform in ("facebook", "instagram"):
            # Page token: /me is the Page; the same endpoint answers Messenger and Instagram DMs (24-hour window).
            body = {"recipient": {"id": target_id}, "message": {"text": text}, "messaging_type": "RESPONSE"}
            data = check(self.http.post(f"{self.graph}/me/messages", params={"access_token": token}, json=body),
                         PublishError)
            return str(data.get("message_id", ""))
        if kind == "comment" and platform == "instagram":
            data = check(self.http.post(f"{self.graph}/{target_id}/replies",
                                        data={"message": text, "access_token": token}), PublishError)
            return str(data.get("id", ""))
        if kind == "comment" and platform == "facebook":
            data = check(self.http.post(f"{self.graph}/{target_id}/comments",
                                        data={"message": text, "access_token": token}), PublishError)
            return str(data.get("id", ""))
        raise PublishError(f"Antworten auf {platform}/{kind} nicht möglich.")

    def recent_instagram_media(self, ig_id: str, token: str, limit: int = 10) -> list[dict]:
        """The account's latest posts: [{id, caption, ts}]. Used to see whether a publish that Instagram answered with
        an error actually went out."""
        data = check(self.http.get(f"{self.graph}/{ig_id}/media", params={
            "fields": "id,caption,timestamp", "limit": limit, "access_token": token}), PublishError)
        return [{"id": str(m["id"]), "caption": (m.get("caption") or "").strip(),
                 "ts": parse_graph_ts(m.get("timestamp"))} for m in data.get("data") or [] if m.get("id")]

    def recent_page_comments(self, page_id: str, token: str, *, max_posts: int = 25) -> list[dict]:
        """Top-level comments under the Page's recent posts: [{id, text, sender_id, sender_name, ts, post_id}].
        Fallback for the feed webhook, which Meta does not always deliver; the Page's own comments are skipped."""
        data = check(self.http.get(f"{self.graph}/{page_id}/feed", params={
            "fields": "id,comments.filter(toplevel).limit(25){id,from,message,created_time}",
            "limit": max_posts, "access_token": token}), PublishError)
        out = []
        for post in data.get("data") or []:
            for c in (post.get("comments") or {}).get("data") or []:
                frm = c.get("from") or {}
                sender = str(frm.get("id", ""))
                text = (c.get("message") or "").strip()
                if not c.get("id") or not text or sender == page_id:
                    continue
                out.append({"id": str(c["id"]), "text": text, "sender_id": sender, "sender_name": frm.get("name", ""),
                            "ts": parse_graph_ts(c.get("created_time")), "post_id": str(post.get("id", ""))})
        return out

    def subscribe_page(self, page_id: str, token: str) -> None:
        """Subscribe the Page (and its linked Instagram account) to message and comment webhooks for this app."""
        check(self.http.post(f"{self.graph}/{page_id}/subscribed_apps",
                             data={"subscribed_fields": "messages,feed", "access_token": token}), PublishError)


VIDEO_TRIES = 28  # x 3 s of polling; stays below the 100 s timeout of the proxy in front of the admin


def parse_expiry(seconds) -> datetime | None:
    if not seconds:
        return None
    return datetime.now(timezone.utc) + timedelta(seconds=int(seconds))


def parse_graph_ts(value) -> datetime | None:
    """Graph timestamps look like 2026-12-19T14:13:47+0000."""
    try:
        return datetime.strptime(value or "", "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
