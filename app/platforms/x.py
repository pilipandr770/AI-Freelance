"""X API v2, OAuth 2.0 Authorization Code with PKCE (confidential client).

Docs: https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token
Account must carry the "Automated" label (set in X profile settings).
Images: downloaded from their public URL, uploaded with POST /2/media/upload (media.write) and attached
(up to 4 per post). Videos are not sent to X.
"""
import base64
import hashlib
from urllib.parse import urlencode

from .base import ConnectionData, Provider, PublishError, check
from .meta import parse_expiry

# media.write + users.write: upload and set the profile picture (connections made before need a reconnect)
SCOPES = ["tweet.read", "tweet.write", "users.read", "users.write", "media.write", "offline.access"]
API = "https://api.x.com/2"
MAX_IMAGES = 4  # X allows at most 4 images per post
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # X limit for images
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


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
        return self.publish_carousel(platform, external_id, token, text, [image_url] if image_url else [])

    def publish_carousel(self, platform: str, external_id: str, token: str, text: str, image_urls: list[str]) -> str:
        """Post with 0..4 images; a longer carousel keeps its first 4 slides (X allows no more)."""
        auth = {"Authorization": f"Bearer {token}"}
        body: dict = {"text": text}
        media_ids = [self._upload_image(auth, url) for url in image_urls[:MAX_IMAGES]]
        if media_ids:
            body["media"] = {"media_ids": media_ids}
        data = check(self.http.post(f"{API}/tweets", json=body, headers=auth), PublishError)
        return data["data"]["id"]

    def _upload_image(self, auth: dict, url: str) -> str:
        """Fetch a draft image from its public URL and upload it to X; returns the media id."""
        try:
            resp = self.http.get(url, follow_redirects=True)
        except Exception as exc:  # network trouble: name the image, not the stack
            raise PublishError(f"Bild für X nicht abrufbar: {type(exc).__name__}") from None
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if resp.status_code != 200 or ctype not in IMAGE_TYPES:
            raise PublishError(f"Bild für X nicht abrufbar (HTTP {resp.status_code}, {ctype or 'ohne Typ'}).")
        if len(resp.content) > MAX_IMAGE_BYTES:
            raise PublishError("Bild für X zu groß (höchstens 5 MB).")
        ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}[ctype]
        up = check(self.http.post(f"{API}/media/upload", headers=auth,
                                  files={"media": (f"image.{ext}", resp.content, ctype)},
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
