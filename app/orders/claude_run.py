"""One Claude call that writes a German report draft, with cost accounting for the transparency report."""
import anthropic

from ..config import Settings
from .. import usage as api_usage
from .pricing import api_cost_usd


def write_report(system: str, prompt: str | list, settings: Settings, *, client: anthropic.Anthropic | None = None,
                 web_searches: int = 0, skill: str = "", max_tokens: int = 32000, task: str = "report") -> tuple[str, dict]:
    client = client or anthropic.Anthropic(api_key=settings.anthropic_api_key)
    messages = [{"role": "user", "content": prompt}]
    tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": web_searches}] if web_searches else []
    totals = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "web_searches": 0}
    models: list[str] = []
    for _ in range(4):  # server-side web search may pause a long turn; continue it
        api_usage.check_budget(task, settings)
        kwargs = dict(model=api_usage.model_for(task, settings), max_tokens=max_tokens, system=system, messages=messages,
                      thinking={"type": "adaptive"}, output_config={"effort": "high"},
                      betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        if tools:
            kwargs["tools"] = tools
        with client.beta.messages.stream(**kwargs) as stream:
            msg = stream.get_final_message()
        api_usage.record_message(task, msg, settings)
        u = msg.usage
        totals["input_tokens"] += u.input_tokens or 0
        totals["output_tokens"] += u.output_tokens or 0
        totals["cache_read_tokens"] += u.cache_read_input_tokens or 0
        totals["cache_write_tokens"] += u.cache_creation_input_tokens or 0
        if u.server_tool_use:
            totals["web_searches"] += getattr(u.server_tool_use, "web_search_requests", 0) or 0
        if msg.model not in models:
            models.append(msg.model)
        if msg.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": msg.content})
            continue
        break
    if msg.stop_reason == "refusal":
        raise RuntimeError("Das Modell hat den Auftrag abgelehnt (refusal). Bitte manuell prüfen.")
    report = "".join(b.text for b in msg.content if b.type == "text").strip()
    if not report:
        raise RuntimeError(f"Leere Antwort (stop_reason={msg.stop_reason}).")
    usd = api_cost_usd(models[-1], totals["input_tokens"], totals["output_tokens"], totals["web_searches"],
                       totals["cache_read_tokens"], totals["cache_write_tokens"])
    return report, {"models": models, "skill": skill, **totals, "api_cost_usd": round(usd, 4),
                    "api_cost_eur": round(usd * settings.usd_eur, 4)}
