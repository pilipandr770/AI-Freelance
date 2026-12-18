"""X API v2, OAuth 2.0 Authorization Code with PKCE (confidential client).

Docs: https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token
Account must carry the "Automated" label (set in X profile settings).
Posts: text with up to 4 images (media upload endpoint). Video is not supported. No replies/reading here:
X allows AI reply bots only with written approval, and API replies only to posts that mention the account.
"""
import base64
import hashlib
from urllib.parse import urlencode

import httpx

from .base import ConnectionData, Provider, PublishError, check
from .meta import parse_expiry

# media.write + users.write: upload and set the profile picture (connections made before need a reconnect)
SCOPES = ["tweet.read", "tweet.write", "users.read", "users.write", "media.write", "offline.access"]
API = "https://api.x.com/2"
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class XProvider(Provider):
    key = "x"
    label = "X"

    def configured(self) -> bool:
        return bool(self.s.x_client_id and self.s.x_client_secret)

    def authorize_url(self, state: str, code_verifier: str) -> str:
        q = {
            "response_type": "code",
            "client_id": self.s.x_client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(SCOPES),
            "state": state,
            "code_challenge": pkce_challenge(code_verifier),
            "code_challenge_method": "S256",
        }
        return f"https://x.com/i/oauth2/authorize?{urlencode(q)}"

    def _token(self, data: dict) -> dict:
        return check(self.http.post(f"{API}/oauth2/token", data=data,
                                    auth=(self.s.x_client_id, self.s.x_client_secret)))

    def exchange(self, code: str, code_verifier: str) -> list[ConnectionData]:
        tok = self._token({
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "code_verifier": code_verifier,
        })
        me = check(self.http.get(f"{API}/users/me", headers={"Authorization": f"Bearer {tok['access_token']}"}))
        user = me["data"]
        return [ConnectionData("x", user["id"], "@" + user.get("username", ""), tok["access_token"],
                               refresh_token=tok.get("refresh_token"), expires_at=parse_expiry(tok.get("expires_in")),
                               scopes=tok.get("scope", "").split())]

    def refresh(self, refresh_token: str) -> dict:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def publish(self, platform: str, external_id: str, token: str, text: str, image_url: str = "") -> str:
        return self._tweet(token, text, [image_url] if image_url else [])

    def publish_carousel(self, platform: str, external_id: str, token: str, text: str, image_urls: list[str]) -> str:
        """X shows up to 4 images in one post; further slides are left out (the draft page says so)."""
        return self._tweet(token, text, image_urls[:MAX_IMAGES])

    def _tweet(self, token: str, text: str, image_urls: list[str]) -> str:
        body: dict = {"text": text}
        if image_urls:
            body["media"] = {"media_ids": [self._upload(token, *self._download(u)) for u in image_urls]}
        data = check(self.http.post(f"{API}/tweets", json=body,
                                    headers={"Authorization": f"Bearer {token}"}), PublishError)
        return data["data"]["id"]

    def _download(self, url: str) -> tuple[bytes, str]:
        """Fetch one of our own https image URLs (no redirects, size and type checked)."""
        if not url.startswith("https://"):
            raise PublishError("Bild-URL muss https sein.")
        try:
            resp = self.http.get(url, follow_redirects=False)
        except httpx.HTTPError as exc:
            raise PublishError(f"Bild konnte nicht geladen werden: {exc.__class__.__name__}") from None
        mime = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if resp.status_code != 200 or mime not in IMAGE_TYPES:
            raise PublishError("Bild konnte nicht geladen werden oder hat ein ungültiges Format (JPEG, PNG, GIF, WebP).")
        if len(resp.content) > MAX_IMAGE_BYTES:
            raise PublishError("Bild ist größer als 5 MB (Limit von X).")
        return resp.content, mime

    def _upload(self, token: str, image: bytes, mime: str) -> str:
        up = check(self.http.post(f"{API}/media/upload", headers={"Authorization": f"Bearer {token}"},
                                  files={"media": ("image" + IMAGE_TYPES[mime], image, mime)},
                                  data={"media_category": "tweet_image"}), PublishError)
        media_id = str((up.get("data") or {}).get("id") or up.get("media_id_string") or "")
        if not media_id:
            raise PublishError("X hat keine Medien-ID geliefert.")
        return media_id

    def set_profile_picture(self, token: str, image: bytes) -> str:
        """Upload the JPEG (POST /2/media/upload) and make it the profile image (PUT /2/users/me/profile_image)."""
        auth = {"Authorization": f"Bearer {token}"}
        up = check(self.http.post(f"{API}/media/upload", headers=auth,
                                  files={"media": ("avatar.jpg", image, "image/jpeg")},
                                  data={"media_category": "tweet_image"}), PublishError)
        media_id = str((up.get("data") or {}).get("id") or up.get("media_id_string") or "")
        if not media_id:
            raise PublishError("X hat keine Medien-ID geliefert.")
        check(self.http.put(f"{API}/users/me/profile_image", headers=auth, json={"media_id": media_id}), PublishError)
        return media_id
