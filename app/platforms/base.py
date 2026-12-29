import re
from dataclasses import dataclass, field
from datetime import datetime

import httpx

# How many hashtags each network uses: Instagram allows 5 since December 2025, Threads turns only one into a
# topic tag (the rest would stay as clutter), on Facebook, X and LinkedIn a few at most help.
HASHTAG_LIMIT = {"instagram": 5, "threads": 1, "facebook": 3, "x": 2, "linkedin": 3}
_TAG = re.compile(r"(?<![\w&/])#[^\s#.,;:!?()\[\]\"'„“]+")


def limit_hashtags(text: str, platform: str) -> str:
    """Keep the first N hashtags (the writer puts the most important first) and drop the rest."""
    limit = HASHTAG_LIMIT.get(platform)
    if limit is None:
        return text
    seen = 0

    def keep(m):
        nonlocal seen
        seen += 1
        return m.group(0) if seen <= limit else ""
    out = _TAG.sub(keep, text)
    if seen <= limit:
        return text
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", out)).rstrip()


# A bare address such as "astro.andrii-it.de" is plain text on Facebook, Threads and LinkedIn; only "https://..." is tapped.
_TLDS = "de|com|org|net|eu|io|app|ai|shop|info|at|ch"
_BARE = re.compile(rf"(?<![\w@/.:#=&-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:{_TLDS}))(?![\w@-])((?:/[^\s]*)?)", re.I)
_URL = re.compile(r"https?://[^\s]+", re.I)
BIO_HINT = "🔗 Link in der Bio"


def _trim(path: str) -> tuple[str, str]:
    """Split trailing sentence punctuation off a matched path."""
    tail = ""
    while path and path[-1] in ".,;:!?)»“\"'":
        tail, path = path[-1] + tail, path[:-1]
    return path, tail


def linkify(text: str, platform: str = "") -> str:
    """Make addresses clickable: add https:// to bare ones. Instagram captions never contain tappable links, so
    there the address stays readable and the caption points to the link in the profile."""
    def fix(m):
        path, tail = _trim(m.group(2))
        return f"https://{m.group(1)}{path}{tail}"
    out = _BARE.sub(fix, text)
    if platform == "instagram" and _URL.search(out) and BIO_HINT not in out:
        out = re.sub(r"https?://", "", out)
        out = f"{out.rstrip()}\n\n{BIO_HINT}"
    return out


AI_LABEL = "🤖 KI-generiert"
X_MAX = 280  # X counts a link as 23 characters, an emoji or a non-Latin character as 2
_X_URL = re.compile(r"https?://\S+")


def x_weight(text: str) -> int:
    t = _X_URL.sub("x" * 23, text)
    return sum(1 if ord(c) <= 0x10FF or 0x2000 <= ord(c) <= 0x203F else 2 for c in t)


def fit_x(text: str, limit: int = X_MAX) -> str:
    """Shorten a post for X (no Premium: 280). Links and the AI label stay; the running text is cut at a word
    boundary and ends with an ellipsis."""
    text = text.strip()
    if x_weight(text) <= limit:
        return text
    label = AI_LABEL if text.endswith(AI_LABEL) else ""
    core = text[: len(text) - len(label)].strip() if label else text
    urls = list(dict.fromkeys(_X_URL.findall(core)))
    head = re.sub(r"[ \t]{2,}", " ", _X_URL.sub("", core)).strip()
    head = re.sub(r"\n{3,}", "\n\n", head)
    suffix = "".join(f"\n\n{u}" for u in urls[:1]) + "".join(f"\n{u}" for u in urls[1:]) + (f"\n\n{label}" if label else "")
    budget = limit - x_weight(suffix) - 1
    if budget < 20:  # no room for text beside links and label: keep the links, drop the rest
        return (head[:0] + suffix).strip()
    if x_weight(head) > budget:
        while head and x_weight(head) > budget:
            head = head[:-1]
        cut = head.rfind(" ")
        head = (head[:cut] if cut > budget // 2 else head).rstrip(" ,;:.-\n")
        head += "…"
    return (head + suffix).strip()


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
            codes = ", ".join(f"{k} {detail[k]}" for k in ("code", "error_subcode", "fbtrace_id") if detail.get(k))
            detail = (detail.get("message") or str(detail)) + (f" [{codes}]" if codes else "")  # codes tell Meta's limits apart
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
