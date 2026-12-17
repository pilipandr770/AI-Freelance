"""Notifications to the owner via Telegram. Felix writes first to exactly one person: the owner
(TELEGRAM_OWNER_CHAT_ID). The bot never answers or messages anyone else."""
import logging

import httpx

from ..config import Settings

log = logging.getLogger("felix.telegram")


def notify_owner(text: str, s: Settings, *, client: httpx.Client | None = None) -> bool:
    if not (s.telegram_bot_token and s.telegram_owner_chat_id):
        return False
    http = client or httpx.Client(timeout=15)
    try:
        r = http.post(f"https://api.telegram.org/bot{s.telegram_bot_token}/sendMessage",
                      json={"chat_id": s.telegram_owner_chat_id, "text": text[:4000],
                            "disable_web_page_preview": True})
        return r.status_code == 200
    except httpx.HTTPError as exc:  # never break the inbox because Telegram is down; never log the token
        log.warning("telegram notify failed: %s", type(exc).__name__)
        return False
