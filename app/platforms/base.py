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


def fetch_image(http: httpx.Client, url: str, types: dict[str, str], max_bytes: int = 5 * 1024 * 1024) -> tuple[bytes, str]:
    """Fetch one of our own https image URLs for upload to a network: no redirects, type and size checked."""
    if not url.startswith("https://"):
        raise PublishError("Bild-URL muss https sein.")
    try:
        resp = http.get(url, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise PublishError(f"Bild konnte nicht geladen werden: {exc.__class__.__name__}") from None
    mime = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    if resp.status_code != 200 or mime not in types:
        names = ", ".join(sorted({t.split("/")[1].upper() for t in types}))
        raise PublishError(f"Bild konnte nicht geladen werden oder hat ein ungültiges Format ({names}).")
    if len(resp.content) > max_bytes:
        raise PublishError(f"Bild ist größer als {max_bytes // (1024 * 1024)} MB.")
    return resp.content, mime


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

    def publish_media(self, platform: str, external_id: str, token: str, text: str, image_urls: list[str]) -> str:
        """Post with 0..n images. Platforms without carousel support post a single image, or text only when
        several images were given (the draft page says so)."""
        if len(image_urls) > 1 and hasattr(self, "publish_carousel"):
            return self.publish_carousel(platform, external_id, token, text, image_urls)
        return self.publish(platform, external_id, token, text, image_urls[0] if len(image_urls) == 1 else "")

    def publish_video(self, platform: str, external_id: str, token: str, text: str, video_url: str) -> str:
        raise PublishError("Video wird auf dieser Plattform noch nicht unterstützt.")

    def wait_ready(self, url: str, params: dict, field: str, done=("FINISHED",), tries: int = 10) -> None:
        """Poll a media container until the platform has fetched the image (Instagram/Threads)."""
        import time
        status = ""
        for _ in range(tries):
            data = check(self.http.get(url, params=params), PublishError)
            status = str(data.get(field, "")).upper()
            if status in done:
                return
            if status in ("ERROR", "EXPIRED"):
                break
            getattr(self, "sleep", time.sleep)(3)
        raise PublishError(f"Medien nicht bereit (Status {status or 'unbekannt'}).")
