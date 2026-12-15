"""X API v2, OAuth 2.0 Authorization Code with PKCE (confidential client).

Docs: https://docs.x.com/fundamentals/authentication/oauth-2-0/user-access-token
Account must carry the "Automated" label (set in X profile settings).
Images need the media upload endpoint; phase 1 posts text only (link stays in the profile).
"""
import base64
import hashlib
from urllib.parse import urlencode

from .base import ConnectionData, Provider, PublishError, check
from .meta import parse_expiry

SCOPES = ["tweet.read", "tweet.write", "users.read", "offline.access"]
API = "https://api.x.com/2"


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
        if image_url:
            raise PublishError("Bilder für X kommen in Phase 2. Bitte ohne Bild posten.")
        data = check(self.http.post(f"{API}/tweets", json={"text": text},
                                    headers={"Authorization": f"Bearer {token}"}), PublishError)
        return data["data"]["id"]
