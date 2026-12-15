from dataclasses import dataclass, field
from datetime import datetime

import httpx


class OAuthError(Exception):
    pass


class PublishError(Exception):
    pass


@dataclass
class ConnectionData:
    platform: str
    external_id: str
    display_name: str
    access_token: str
    refresh_token: str | None = None
    expires_at: datetime | None = None
    scopes: list[str] = field(default_factory=list)


def check(resp: httpx.Response, err=OAuthError) -> dict:
    """Return JSON body or raise with the platform's error message (never the token)."""
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400 or (isinstance(data, dict) and "error" in data and resp.status_code != 200):
        detail = data.get("error") if isinstance(data, dict) else None
        if isinstance(detail, dict):
            detail = detail.get("message") or detail
        raise err(f"HTTP {resp.status_code}: {detail or data.get('detail') or resp.text[:300]}")
    return data


class Provider:
    """Interface for an OAuth platform. Subclasses take an httpx.Client so tests can mock HTTP."""

    key: str = ""
    label: str = ""

    def __init__(self, settings, client: httpx.Client | None = None):
        self.s = settings
        self.http = client or httpx.Client(timeout=30)

    @property
    def redirect_uri(self) -> str:
        return f"{self.s.base_url}/admin/oauth/{self.key}/callback"

    def configured(self) -> bool:
        raise NotImplementedError

    def authorize_url(self, state: str, code_verifier: str) -> str:
        raise NotImplementedError

    def exchange(self, code: str, code_verifier: str) -> list[ConnectionData]:
        raise NotImplementedError

    def publish(self, platform: str, external_id: str, token: str, text: str, image_url: str = "") -> str:
        raise NotImplementedError
