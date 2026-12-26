"""API cost ledger and model routing.

Every paid call (Claude, Gemini, OpenAI) is booked in `api_usage` so that the owner sees who costs what, today and in
total (/admin/api-kosten). Booking never breaks the real work: errors are logged and swallowed.

Model routing: each task has its own model. Order of precedence: the owner's choice on /admin/api-kosten (settings table),
then the env variable MODEL_<TASK> (e.g. MODEL_INBOX_REPLY), then DEFAULT_MODELS, then CLAUDE_MODEL. Short chat answers run
on a small model, long reports on a large one.
"""
import logging
from datetime import datetime, timezone

from sqlalchemy import func, select

from . import models
from .config import Settings, settings as default_settings
from .db import SessionLocal
from .orders import pricing

log = logging.getLogger("felix.usage")

# task -> (label for the admin page, default model or "" = CLAUDE_MODEL)
TASKS: dict[str, tuple[str, str]] = {
    "inbox_reply": ("Antworten in Chats und Kommentaren", "claude-haiku-5-5"),
    "inbox_shorten": ("Antworten kürzen (Direktnachricht-Limit)", "claude-haiku-5-5"),
    "entwickler": ("Projekt-Assistent auf /entwickler", "claude-sonnet-5-5"),
    "panel_persona": ("Markt-Panel: Antworten der Personen", "claude-sonnet-5-5"),
    "ki_news": ("KI-Nachrichten für die Redaktion", ""),
    "carousel": ("Karussell-Texte", ""),
    "report": ("Berichte und Prüfungen für Kunden", ""),
    "documents": ("Dokumente und Präsentationen (Skills)", ""),
    "sponsor": ("Texte für Sponsoren-Posts", ""),
    "songs": ("Liedtexte für Songs auf Bestellung", ""),
    "gesetze": ("Gesetze-Bericht", ""),
}
SETTING_PREFIX = "model."


class BudgetExceeded(RuntimeError):
    """The daily or monthly API ceiling is reached: no new paid call until it resets (owner can raise it in .env)."""


def _spent(since: datetime) -> float:
    with SessionLocal() as db:
        return float(db.scalar(select(func.coalesce(func.sum(models.ApiUsage.cost_eur), 0.0)).where(
            models.ApiUsage.created_at >= since)) or 0.0)


def check_budget(task: str = "", s: Settings | None = None) -> None:
    """Call before every paid API call. Raises BudgetExceeded at the ceiling, warns the owner by e-mail at 80 % (once a
    day). A database error never blocks work (fail open): the ledger is an estimate, not an access control."""
    s = s or default_settings
    if s.api_daily_cap_eur <= 0 and s.api_monthly_cap_eur <= 0:
        return
    now = datetime.now(timezone.utc)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        limits = [("Tag", s.api_daily_cap_eur, _spent(day), "API_DAILY_CAP_EUR"),
                  ("Monat", s.api_monthly_cap_eur, _spent(day.replace(day=1)), "API_MONTHLY_CAP_EUR")]
    except Exception:
        log.warning("api budget not readable")
        return
    for label, cap, spent, env in limits:
        if cap <= 0:
            continue
        if spent >= cap:
            _alert(f"budget-stop-{label[0]}", f"Felix: API-Limit ({label}) erreicht",
                   f"Die geschätzten API-Kosten ({label}) liegen bei {spent:.2f} € von {cap:.2f} €. Neue bezahlte "
                   f"KI-Aufrufe sind gestoppt, bis der {label} vorbei ist. Limit ändern: {env} in der .env.", s)
            raise BudgetExceeded(f"API-Limit ({label}) erreicht: {spent:.2f} € von {cap:.2f} €")
        if spent >= 0.8 * cap:
            _alert(f"budget-80-{label[0]}", f"Felix: API-Kosten ({label}) bei 80 %",
                   f"Die geschätzten API-Kosten ({label}) liegen bei {spent:.2f} € von {cap:.2f} €. Bei 100 % stoppt "
                   f"Felix neue bezahlte KI-Aufrufe. Limit ändern: {env} in der .env.", s)


def _alert(key: str, subject: str, body: str, s: Settings) -> None:
    from . import monitor
    monitor.alert_once(key, subject, body, s)


def choices() -> list[str]:
    return list(pricing.MODEL_PRICES_USD)


def model_for(task: str, s: Settings | None = None) -> str:
    """The model for this task. Falls back to CLAUDE_MODEL if nothing is configured or the database is unreachable."""
    s = s or default_settings
    try:
        with SessionLocal() as db:
            row = db.get(models.Setting, SETTING_PREFIX + task)
            if row is not None and row.value in pricing.MODEL_PRICES_USD:
                return row.value
    except Exception:  # pragma: no cover - the model choice must never stop a job
        log.warning("model setting for %s not readable", task)
    from os import environ
    env = (environ.get("MODEL_" + task.upper()) or "").strip()
    return env or TASKS.get(task, ("", ""))[1] or s.claude_model


def record(task: str, model: str, cost_usd: float, s: Settings | None = None, *, provider: str = "anthropic",
           input_tokens: int = 0, output_tokens: int = 0, cache_tokens: int = 0, units: int = 0, note: str = "") -> None:
    s = s or default_settings
    try:
        with SessionLocal() as db:
            db.add(models.ApiUsage(provider=provider, task=task[:48], model=(model or "")[:64], input_tokens=input_tokens,
                                   output_tokens=output_tokens, cache_tokens=cache_tokens, units=units,
                                   cost_eur=round(cost_usd * s.usd_eur, 6), note=note[:200]))
            db.commit()
    except Exception:
        log.warning("could not book api usage for %s", task)


def record_message(task: str, msg, s: Settings | None = None) -> None:
    """Book one Anthropic response (usage of a messages.create / stream result)."""
    try:
        u = msg.usage
        cache_r = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_w = getattr(u, "cache_creation_input_tokens", 0) or 0
        searches = 0
        tool = getattr(u, "server_tool_use", None)
        if tool:
            searches = getattr(tool, "web_search_requests", 0) or 0
        usd = pricing.api_cost_usd(msg.model, u.input_tokens or 0, u.output_tokens or 0, searches, cache_r, cache_w)
        record(task, msg.model, usd, s, input_tokens=u.input_tokens or 0, output_tokens=u.output_tokens or 0,
               cache_tokens=cache_r + cache_w, units=searches)
    except Exception:
        log.warning("could not read usage of a %s response", task)
