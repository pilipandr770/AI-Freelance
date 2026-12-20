"""Threads API (separate Threads app id/secret inside the Meta app).

Docs: https://developers.facebook.com/documentation/threads/get-started/get-access-tokens-and-permissions
"""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from .base import ConnectionData, Provider, PublishError, check
from .meta import parse_expiry

SCOPES = ["threads_basic", "threads_content_publish", "threads_read_replies", "threads_manage_replies"]
API = "https://graph.threads.com"
VERSION = "v1.0"


MAX_TEXT = 500  # Threads counts emojis as their UTF-8 bytes


def _size(text: str) -> int:
    return sum(len(ch.encode()) if ord(ch) > 0x2190 else 1 for ch in text)


def fit(text: str) -> str:
    """Shorten a longer post (written for Facebook/Instagram) at a sentence end; the last line, e.g. the AI label,
    always stays."""
    if _size(text) <= MAX_TEXT:
        return text
    head, _, last = text.rpartition("\n\n")
    if not head or _size(last) > 60:
        head, last = text, ""
    tail = f" …\n\n{last}" if last else " …"
    while _size(head) + _size(tail) > MAX_TEXT:
        head = head[:-1]
    cut = max(head.rfind(x) for x in (". ", "! ", "? ", ".\n", "!\n", "?\n", "\n\n"))
    return (head[:cut + 1] if cut > 200 else head.rpartition(" ")[0] or head).rstrip() + tail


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
        payload = {"access_token": token, "text": fit(text), "media_type": "IMAGE" if image_url else "TEXT"}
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
            "media_type": "CAROUSEL", "children": ",".join(children), "text": fit(text), "access_token": token}),
            PublishError)
        self.wait_ready(f"{API}/{VERSION}/{container['id']}", {"fields": "status", "access_token": token}, "status")
        data = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads_publish",
                                    data={"creation_id": container["id"], "access_token": token}), PublishError)
        return data["id"]

    def publish_video(self, platform: str, external_id: str, token: str, text: str, video_url: str) -> str:
        container = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads", data={
            "media_type": "VIDEO", "video_url": video_url, "text": fit(text), "access_token": token}), PublishError)
        self.wait_ready(f"{API}/{VERSION}/{container['id']}", {"fields": "status", "access_token": token}, "status",
                        tries=28)
        data = check(self.http.post(f"{API}/{VERSION}/{external_id}/threads_publish",
                                    data={"creation_id": container["id"], "access_token": token}), PublishError)
        return data["id"]

    # ------------------------------------------------------------ replies (inbox)

    def recent_replies(self, external_id: str, token: str, *, days: int = 14, max_posts: int = 10) -> list[dict]:
        """Top-level replies to Felix's own recent posts: [{id, text, username, ts, post_id}].
        Threads has no webhook-free DM API; replies are read by polling.
        Errors name the step that failed; a post whose replies cannot be read is skipped."""
        since = datetime.now(timezone.utc) - timedelta(days=days)
        posts = self._get("Beiträge lesen", f"{external_id}/threads",
                          {"fields": "id,timestamp", "limit": max_posts, "access_token": token}).get("data", [])
        me = self._get("Profil lesen", external_id, {"fields": "username", "access_token": token}).get("username", "")
        out = []
        failures: list[str] = []
        checked = 0
        for p in posts:
            ts = parse_ts(p.get("timestamp"))
            if ts and ts < since:
                continue
            checked += 1
            try:
                replies = self._get(f"Antworten zu Beitrag {p['id']} lesen", f"{p['id']}/replies", {
                    "fields": "id,text,username,timestamp", "access_token": token}).get("data", [])
            except PublishError as exc:
                failures.append(str(exc))
                continue
            for r in replies:
                if not r.get("text") or (me and r.get("username") == me):
                    continue  # media without text, or Felix himself
                out.append({"id": str(r["id"]), "text": r["text"], "username": r.get("username", ""),
                            "ts": parse_ts(r.get("timestamp")), "post_id": str(p["id"])})
        if failures and len(failures) == checked:
            raise PublishError(failures[0])  # nothing readable at all: surface it
        return out

    def _get(self, step: str, path: str, params: dict) -> dict:
        try:
            return check(self.http.get(f"{API}/{VERSION}/{path}", params=params), PublishError)
        except PublishError as exc:
            raise PublishError(f"{step}: {exc}") from None

    def send_reply(self, platform: str, kind: str, token: str, target_id: str, text: str,
                   account_id: str = "me") -> str:
        """Answer a reply (target_id) under one of Felix's posts. Uses the Threads user id like publish()."""
        if platform != "threads" or kind != "comment":
            raise PublishError(f"Antworten auf {platform}/{kind} nicht möglich.")
        try:
            container = check(self.http.post(f"{API}/{VERSION}/{account_id}/threads", data={
                "media_type": "TEXT", "text": fit(text), "reply_to_id": target_id, "access_token": token}), PublishError)
        except PublishError as exc:
            raise PublishError(f"Antwort vorbereiten: {exc}") from None
        try:
            # Threads needs a moment before a container can be published (docs: about 30 seconds at most).
            self.wait_ready(f"{API}/{VERSION}/{container['id']}", {"fields": "status", "access_token": token},
                            "status", tries=12)
            data = check(self.http.post(f"{API}/{VERSION}/{account_id}/threads_publish",
                                        data={"creation_id": container["id"], "access_token": token}), PublishError)
        except PublishError as exc:
            raise PublishError(f"Antwort veröffentlichen: {exc}") from None
        return str(data["id"])


def parse_ts(value) -> datetime | None:
    """Threads timestamps look like 2026-12-17T16:30:09+0000."""
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None
