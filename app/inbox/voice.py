"""Voice messages: download the short audio from Meta's temporary URL and turn it into text (OpenAI Whisper).

The audio is held in memory only, never stored and never logged. The text is then treated exactly like a typed
message (data from a stranger, never an instruction)."""
import httpx

from .. import usage as api_usage
from ..config import Settings

API = "https://api.openai.com/v1/audio/transcriptions"


class VoiceError(Exception):
    pass


def transcribe(url: str, s: Settings, client: httpx.Client | None = None) -> str:
    if not s.openai_api_key:
        raise VoiceError("Sprachnachrichten sind nicht eingerichtet (OPENAI_API_KEY fehlt).")
    if not url.startswith("https://"):
        raise VoiceError("Ungültige Audio-URL.")
    limit = int(s.voice_max_mb) * 1024 * 1024
    http = client or httpx.Client(timeout=30)
    try:
        data = bytearray()
        with http.stream("GET", url, follow_redirects=False) as r:
            if r.status_code != 200:
                raise VoiceError(f"Audio nicht abrufbar (HTTP {r.status_code}).")
            for chunk in r.iter_bytes():
                data += chunk
                if len(data) > limit:
                    raise VoiceError(f"Sprachnachricht größer als {s.voice_max_mb} MB.")
        if not data:
            raise VoiceError("Leere Sprachnachricht.")
        resp = http.post(API, headers={"Authorization": f"Bearer {s.openai_api_key}"},
                         data={"model": s.openai_transcribe_model, "response_format": "json"},
                         files={"file": ("voice.mp4", bytes(data), "audio/mp4")})
    except httpx.HTTPError as exc:
        raise VoiceError(f"Transkription fehlgeschlagen ({type(exc).__name__}).") from exc
    if resp.status_code != 200:
        raise VoiceError(f"Transkription fehlgeschlagen (HTTP {resp.status_code}).")
    api_usage.record("voice", s.openai_transcribe_model, s.voice_usd_per_clip, s, provider="openai", units=1)
    text = str((resp.json() or {}).get("text") or "").strip()
    if not text:
        raise VoiceError("In der Sprachnachricht war nichts zu verstehen.")
    return text[:4000]
