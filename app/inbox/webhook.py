"""Meta webhook for Felix's own Facebook page and Instagram account: direct messages and comments.

Docs: https://developers.facebook.com/docs/graph-api/webhooks/getting-started
Meta signs each POST with the app secret (header X-Hub-Signature-256: sha256=<hex HMAC of the raw body>).
Only events for accounts Felix has connected are kept; Felix's own messages (echoes, own comments) are dropped,
so Felix never answers himself.
"""
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timezone


VOICE_PLACEHOLDER = "[Sprachnachricht]"


@dataclass
class Incoming:
    platform: str  # facebook | instagram
    kind: str  # dm | comment
    account_id: str
    external_id: str
    sender_id: str
    sender_name: str
    text: str
    ref_id: str = ""
    ts: datetime | None = None  # when the person wrote it (Meta's timestamp), for the 24-hour window
    audio_url: str = ""  # voice message: Meta's temporary download URL (never stored with the message text)


def signature_ok(body: bytes, header: str, app_secret: str) -> bool:
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(header.removeprefix("sha256="), expected)


def _ts(value) -> datetime | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v > 1e11:  # milliseconds
        v /= 1000
    return datetime.fromtimestamp(v, timezone.utc)


def _dm(platform: str, account_id: str, ev: dict) -> Incoming | None:
    msg = ev.get("message") or {}
    sender = str((ev.get("sender") or {}).get("id", ""))
    if not msg or msg.get("is_echo") or msg.get("is_deleted") or not sender or sender == account_id:
        return None
    text = (msg.get("text") or "").strip()
    audio_url = ""
    if not text:
        audio_url = next((str((a.get("payload") or {}).get("url") or "") for a in msg.get("attachments") or []
                          if a.get("type") == "audio"), "")
        if not audio_url.startswith("https://"):
            audio_url = ""
        # voice messages are transcribed later; stickers and images: Felix reads only text, the owner sees a note
        text = VOICE_PLACEHOLDER if audio_url else ("[Anhang ohne Text]" if msg.get("attachments") else "")
    if not text or not msg.get("mid"):
        return None
    return Incoming(platform, "dm", account_id, f"{platform}:dm:{msg['mid']}", sender, "", text[:4000],
                    ts=_ts(ev.get("timestamp")), audio_url=audio_url)


def _ig_comment(account_id: str, value: dict) -> Incoming | None:
    frm = value.get("from") or {}
    sender = str(frm.get("id", ""))
    if not value.get("id") or not sender or sender == account_id:
        return None
    text = (value.get("text") or "").strip()
    if not text:
        return None
    return Incoming("instagram", "comment", account_id, f"instagram:comment:{value['id']}", sender,
                    "@" + frm["username"] if frm.get("username") else "", text[:4000],
                    str((value.get("media") or {}).get("id", "")))


def _fb_comment(account_id: str, value: dict) -> Incoming | None:
    if value.get("item") != "comment" or value.get("verb") != "add":
        return None
    frm = value.get("from") or {}
    sender = str(frm.get("id", ""))
    if not value.get("comment_id") or not sender or sender == account_id:
        return None
    text = (value.get("message") or "").strip()
    if not text:
        return None
    return Incoming("facebook", "comment", account_id, f"facebook:comment:{value['comment_id']}", sender,
                    frm.get("name", ""), text[:4000], str(value.get("post_id", "")))


def parse(payload: dict, own_accounts: set[tuple[str, str]]) -> list[Incoming]:
    """own_accounts: {(platform, external_id)} of connected accounts. Everything else is ignored."""
    obj = payload.get("object")
    platform = {"page": "facebook", "instagram": "instagram"}.get(obj)
    if platform is None:
        return []
    out: list[Incoming] = []
    for entry in payload.get("entry") or []:
        account_id = str(entry.get("id", ""))
        if (platform, account_id) not in own_accounts:
            continue
        for ev in entry.get("messaging") or []:
            item = _dm(platform, account_id, ev)
            if item:
                out.append(item)
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if platform == "instagram" and change.get("field") == "comments":
                item = _ig_comment(account_id, value)
            elif platform == "facebook" and change.get("field") == "feed":
                item = _fb_comment(account_id, value)
            else:
                item = None
            if item:
                out.append(item)
    return out
