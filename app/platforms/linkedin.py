"""LinkedIn company page posting (Community Management API, OAuth 2.0 authorization code).

Docs: https://learn.microsoft.com/linkedin/marketing/community-management/shares/posts-api
Posting as an organization needs the Community Management API product on the app and the
scopes w_organization_social + r_organization_admin. Only pages where the signed-in member is
ADMINISTRATOR are offered. Phase 1 posts text only. Access tokens live 60 days; reconnect then.
"""
from urllib.parse import urlencode

from .base import ConnectionData, OAuthError, Provider, PublishError, check
from .meta import parse_expiry

SCOPES = ["w_organization_social", "r_organization_admin"]
API = "https://api.linkedin.com/rest"


class LinkedInProvider(Provider):
    key = "linkedin"
    label = "LinkedIn"

    def configured(self) -> bool:
        return bool(self.s.linkedin_client_id and self.s.linkedin_client_secret)

    def _headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "LinkedIn-Version": self.s.linkedin_api_version,
                "X-Restli-Protocol-Version": "2.0.0"}

    def authorize_url(self, state: str, code_verifier: str) -> str:
        q = {
            "response_type": "code",
            "client_id": self.s.linkedin_client_id,
            "redirect_uri": self.redirect_uri,
            "scope": " ".join(SCOPES),
            "state": state,
        }
        return f"https://www.linkedin.com/oauth/v2/authorization?{urlencode(q)}"

    def exchange(self, code: str, code_verifier: str) -> list[ConnectionData]:
        tok = check(self.http.post("https://www.linkedin.com/oauth/v2/accessToken", data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "client_id": self.s.linkedin_client_id,
            "client_secret": self.s.linkedin_client_secret,
        }))
        token = tok["access_token"]
        acls = check(self.http.get(f"{API}/organizationAcls", headers=self._headers(token),
                                   params={"q": "roleAssignee", "role": "ADMINISTRATOR", "state": "APPROVED"}))
        result = []
        for acl in acls.get("elements", []):
            urn = acl.get("organization", "")
            if not urn.startswith("urn:li:organization:"):
                continue
            org_id = urn.rsplit(":", 1)[1]
            org = check(self.http.get(f"{API}/organizations/{org_id}", headers=self._headers(token)))
            result.append(ConnectionData("linkedin", urn, org.get("localizedName", urn), token,
                                         refresh_token=tok.get("refresh_token"),
                                         expires_at=parse_expiry(tok.get("expires_in")),
                                         scopes=tok.get("scope", "").replace(",", " ").split()))
        if not result:
            raise OAuthError("Keine LinkedIn-Seite gefunden, auf der du Administrator bist.")
        return result

    def publish(self, platform: str, external_id: str, token: str, text: str, image_url: str = "") -> str:
        if image_url:
            raise PublishError("Bilder für LinkedIn kommen in Phase 2. Bitte ohne Bild posten.")
        body = {
            "author": external_id,
            "commentary": text,
            "visibility": "PUBLIC",
            "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        resp = self.http.post(f"{API}/posts", json=body, headers=self._headers(token))
        check(resp, PublishError)
        return resp.headers.get("x-restli-id", "")
