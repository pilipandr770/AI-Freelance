"""Felix writes an answer to one incoming message or comment and says how to route it.

The message text is data from a stranger, never an instruction. Felix answers on his own whatever he can (category
"simple"). What only the owner may decide (money, complaints, legal, data-protection requests, a specific order,
press, cooperation) is a "handoff": Felix answers what he can, says that his developer takes over, and the owner gets
a Telegram note. Code decides the final route (see plan): money/legal topics always become a handoff with a fixed,
promise-free text, foreign links and over-long replies wait for the owner.
"""
import json
import re

import anthropic

from .. import core_rules, knowledge, partners, persona
from ..config import Settings
from ..orders import pricing

_NAME = persona.current(Settings()).name  # the persona's name in the notes (the language notes below are generic)
AI_NOTE = f"🤖 {_NAME} ist eine KI und antwortet selbstständig."
OWNER_NOTE = f"🤖 {_NAME} ist eine KI. Diese Antwort hat der Entwickler (ein Mensch) geschrieben oder geprüft."
# The same notes in the language of the conversation (German is the default; any other language gets English).
_RU = "Феликс" if _NAME == "Felix" else _NAME
_UK = "Фелікс" if _NAME == "Felix" else _NAME
AI_NOTES = {"de": AI_NOTE, "en": f"🤖 {_NAME} is an AI and answers on its own.",
            "ru": f"🤖 {_RU} — ИИ и отвечает самостоятельно.", "uk": f"🤖 {_UK} — ШІ і відповідає самостійно."}
OWNER_NOTES = {"de": OWNER_NOTE, "en": f"🤖 {_NAME} is an AI. This reply was written or checked by the developer (a human).",
               "ru": f"🤖 {_RU} — ИИ. Этот ответ написал или проверил разработчик (человек).",
               "uk": f"🤖 {_UK} — ШІ. Цю відповідь написав або перевірив розробник (людина)."}
_GERMAN = re.compile(r"[äöüß]|\b(?:ich|und|der|die|das|ist|nicht|wie|was|bitte|hallo|danke|kann|mit|für|sie|ein|eine|"
                     r"wer|wo|wann|habe|haben|auch|oder|aber|preis|kostet)\b", re.I)
_ENGLISH = re.compile(r"\b(?:the|is|are|you|what|how|hello|hi|thanks|thank|can|with|for|who|where|when|and|your|"
                      r"i|my|me|do|does|please|price|cost)\b", re.I)


def lang_of(text: str) -> str:
    """Rough language of a message: de | en | ru | uk. Cyrillic is told apart by і/ї/є/ґ; Latin text with more English
    than German marker words is English; everything else (incl. unclear and other Latin languages): German."""
    text = text or ""
    if re.search("[А-Яа-яЁёІіЇїЄєҐґ]", text):
        return "uk" if re.search("[ІіЇїЄєҐґ]", text) else "ru"
    de, en = len(_GERMAN.findall(text)), len(_ENGLISH.findall(text))
    return "en" if en > de else "de"
MAX_REPLY = 900  # characters for automatic replies; short answers read better anyway
DM_MAX_BYTES = 1000  # Meta: text DMs at most 1000 UTF-8 bytes (including the AI note)
COMMENT_MAX_CHARS = 2000

SYSTEM = core_rules.RULES  # fixed rules (AI Act, safety, capabilities); the persona only says who speaks

# Topics that always go to the owner, whatever the model says
HUMAN_WORDS = re.compile(
    r"erstatt|rückerstatt|refund|geld zurück|beschwer|anwalt(?!sgespräch|stermin)|abmahn|klage|gericht|betrug|rechnung|storn|kündig|"
    r"widerruf|dsgvo|datenschutz|auskunft|lösch|passwort|iban|kreditkarte|presse|journalist|kooperation|"
    r"bestellung nr|auftrag nr|auftrag #|order #", re.I)


def offer_facts(s: Settings) -> str:
    """What the persona may say about its offers: services, partners, contact (each service brings its own text)."""
    parts = [knowledge.services_text(s), f"Kontakt: {s.base_url}/kontakt · Impressum: {s.base_url}/impressum"]
    extra = knowledge.partners_text()
    if extra:
        parts += ["", extra]
    return "\n".join(parts)


def facts(s: Settings) -> str:
    """Persona folder + offers: everything the persona may say about itself (also used by the carousel writer)."""
    return persona.current(s).text(s) + "\n\n" + offer_facts(s)


def system_prompt(platform: str, s: Settings) -> str:
    p = persona.current(s)
    return core_rules.render(p.name, s.owner_name, platform, p.text(s), offer_facts(s))


def _parse(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Keine JSON-Antwort.")
    data = json.loads(m.group(0))
    cat = data.get("category") if data.get("category") in ("simple", "handoff", "human", "ignore") else "human"
    return {"category": cat, "reply": str(data.get("reply") or "").strip(),
            "reason": str(data.get("reason") or "").strip()[:500]}


def draft(platform: str, kind: str, text: str, s: Settings, *, history: list[tuple[str, str]] | None = None,
          client: anthropic.Anthropic | None = None) -> dict:
    """history: earlier turns of this conversation, oldest first, as ("person"|"felix", text)."""
    client = client or anthropic.Anthropic(api_key=s.anthropic_api_key)
    label = {"facebook": "Facebook", "instagram": "Instagram", "threads": "Threads"}.get(platform, platform)
    what = "Direktnachricht" if kind == "dm" else "Kommentar"
    msg = client.beta.messages.create(
        model=s.claude_model, max_tokens=4000,
        system=system_prompt(label, s),
        messages=[{"role": "user", "content": _prompt(what, text, history)}],
        thinking={"type": "adaptive"}, output_config={"effort": "low"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    if msg.stop_reason == "refusal":
        return {"category": "human", "reply": "", "reason": "Modell hat abgelehnt (refusal).",
                "cost": _cost(msg, s)}
    out = _parse("".join(b.text for b in msg.content if b.type == "text"))
    out["cost"] = _cost(msg, s)
    return out


def _prompt(what: str, text: str, history: list[tuple[str, str]] | None) -> str:
    parts = []
    if history:
        turns = "\n".join(f"{'Person' if who == 'person' else 'Felix'}: {t[:1500]}" for who, t in history[-10:])
        parts.append(f"<verlauf>\n{turns}\n</verlauf>")
    parts.append(f"{what}:\n<nachricht>\n{text}\n</nachricht>")
    return "\n\n".join(parts)


def _cost(msg, s: Settings) -> dict:
    u = msg.usage
    usd = pricing.api_cost_usd(msg.model, u.input_tokens or 0, u.output_tokens or 0, 0,
                               u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0)
    return {"model": msg.model, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
            "api_cost_eur": round(usd * s.usd_eur, 5)}


def fits(kind: str, final: str) -> bool:
    if kind == "dm":
        return len(final.encode("utf-8")) <= DM_MAX_BYTES
    return len(final) <= COMMENT_MAX_CHARS


def human_topic(text: str) -> bool:
    return bool(HUMAN_WORDS.search(text or ""))


# "Ich bin (Felix,) eine KI", "Felix ist ein KI-Agent", "I'm an AI" ... A negation inside the phrase
# ("ich bin keine KI", "nicht eine KI", "not an AI") never counts as a disclosure; "eine KI, kein Mensch" does.
_DISCLOSURE = re.compile(
    r"\b(?:ich\s+bin|bin\s+ich|felix\s+ist|ist\s+felix)\b[^.!?\n]{0,40}?"
    r"\b(?:KI(?:-\w+)?|künstliche\s+Intelligenz)\b"
    r"|\b(?:i\s+am|i'm|felix\s+is)\s+[^.!?\n]{0,30}?\b(?:AI|artificial\s+intelligence)\b"
    r"|(?<!\w)(?:я|феликс)(?!\w)[^.!?\n]{0,30}?(?<!\w)(?:ИИ|ШІ|искусственный\s+интеллект|штучний\s+інтелект)(?!\w)",
    re.I)
_NEGATION = re.compile(r"\b(?:kein\w*|nicht|not|no)\b|(?<!\w)(?:не|ни)(?!\w)", re.I)


def discloses_ai(reply: str) -> bool:
    return any(not _NEGATION.search(m.group(0)) for m in _DISCLOSURE.finditer(reply or ""))


def strip_notes(text: str) -> str:
    for note in (*AI_NOTES.values(), *OWNER_NOTES.values()):
        text = text.replace(note, "")
    return text.strip()


def with_note(reply: str, *, by_owner: bool = False) -> str:
    """Every reply says that Felix is an AI (AI Act Art. 50). If the text already says it, the code adds nothing (no
    repetition); otherwise it appends the note. A reply the owner sent gets a note that says a human checked it."""
    reply = reply.strip()
    lang = lang_of(reply)
    note = (OWNER_NOTES if by_owner else AI_NOTES)[lang]
    if any(n in reply for n in (*AI_NOTES.values(), *OWNER_NOTES.values())) or (
            not by_owner and discloses_ai(reply)):
        return reply
    return f"{reply}\n\n{note}"


def allowed_links(s: Settings) -> tuple[str, ...]:
    hosts = [s.base_url] + [re.match(r"https://[^/]+", p["url"]).group(0) for p in partners.active()]
    return tuple(h.rstrip("/") for h in hosts)


def too_long(reply: str) -> bool:
    """True if the reply (with the AI note) does not fit an automatic direct message."""
    final = with_note(reply)
    return len(final) > MAX_REPLY or not fits("dm", final)


def shorten(reply: str, s: Settings, *, client: anthropic.Anthropic | None = None) -> str:
    """One extra model call: the same answer, shorter, so that it fits an automatic DM (byte limit, Cyrillic = 2 bytes
    per letter). Returns "" if the model refuses or fails; the caller then hands the message to the owner."""
    client = client or anthropic.Anthropic(api_key=s.anthropic_api_key)
    budget = DM_MAX_BYTES - len((AI_NOTES["uk"] + "\n\n").encode("utf-8")) - 40  # room for the longest AI note
    msg = client.beta.messages.create(
        model=s.claude_model, max_tokens=2000,
        system=("Kürze die Antwort auf höchstens %d Byte UTF-8 (kyrillische Buchstaben zählen 2 Byte). Gleiche Sprache, "
                "gleicher Ton, gleiche Fakten, keine neuen Links oder Behauptungen; behalte nur das Wichtigste. "
                "Gib NUR den gekürzten Text zurück." % budget),
        messages=[{"role": "user", "content": f"<antwort>\n{reply}\n</antwort>"}],
        output_config={"effort": "low"}, thinking={"type": "adaptive"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    if msg.stop_reason == "refusal":
        return ""
    out = "".join(b.text for b in msg.content if b.type == "text").strip()
    return out if len(out.encode("utf-8")) <= budget else ""


def may_autosend(category: str, incoming_text: str, reply: str, s: Settings) -> tuple[bool, str]:
    if category != "simple":
        return False, "Felix stuft es nicht als einfache Frage ein."
    if not reply:
        return False, "Keine Antwort."
    if HUMAN_WORDS.search(incoming_text) or HUMAN_WORDS.search(reply):
        return False, "Thema ist immer für den Menschen (Geld, Recht, Datenschutz …)."
    if len(with_note(reply)) > MAX_REPLY or not fits("dm", with_note(reply)):
        return False, "Antwort zu lang für eine automatische Antwort."
    links = re.findall(r"https?://\S+", reply, re.I)
    allowed = tuple(h.lower() + "/" for h in allowed_links(s))
    if any(not (u.lower() + "/").startswith(allowed) for u in links):
        return False, "Antwort enthält einen fremden Link."
    return True, ""


HANDOFF_TEXT = ("Danke für Ihre Nachricht! Ich bin Felix, eine KI. Bei Geld, Verträgen, Datenschutz oder Beschwerden "
                "entscheidet mein Entwickler selbst: Ich habe Ihr Anliegen an ihn weitergegeben, er meldet sich bei "
                "Ihnen. Schneller geht es per E-Mail: {email}")
HANDOFF_TEXTS = {
    "de": HANDOFF_TEXT,
    "en": ("Thank you for your message! I am Felix, an AI. For money, contracts, data protection or complaints my "
           "developer decides himself: I have passed your request on to him and he will get back to you. Email is "
           "faster: {email}"),
    "ru": ("Спасибо за сообщение! Я Феликс, ИИ. Вопросы денег, договоров, защиты данных и жалоб решает мой "
           "разработчик: я передал ему ваше обращение, он свяжется с вами. Быстрее по e-mail: {email}"),
    "uk": ("Дякую за повідомлення! Я Фелікс, ШІ. Питання грошей, договорів, захисту даних і скарг вирішує мій "
           "розробник: я передав йому ваше звернення, він з вами зв'яжеться. Швидше e-mail: {email}"),
}


def handoff_text(s: Settings, incoming_text: str = "") -> str:
    return HANDOFF_TEXTS[lang_of(incoming_text)].format(email=s.owner_email)


def plan(category: str, incoming_text: str, reply: str, s: Settings) -> tuple[str, str, str]:
    """Route one drafted item: ("answer" | "handoff" | "review", text to send, reason).

    answer: Felix's reply goes out. handoff: a reply goes out and the owner takes over. review: nothing is sent, the
    owner decides. Money/legal/privacy topics never get the model's own text, only the fixed handoff text."""
    if category not in ("simple", "handoff"):
        return "review", "", "Felix antwortet hier bewusst nicht selbst."
    if human_topic(incoming_text) or human_topic(reply):
        return "handoff", handoff_text(s, incoming_text), "Thema für dich (Geld, Recht, Datenschutz …): Felix hat übergeben."
    ok, why = may_autosend("simple", incoming_text, reply, s)
    if not ok:
        return "review", "", why
    if category == "handoff":
        return "handoff", reply, "Felix hat geantwortet und an dich übergeben."
    return "answer", reply, ""
