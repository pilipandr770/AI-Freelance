"""Music generators for the songs service. The rest of the service only knows the small interface below, so a
different provider (or a different ElevenLabs plan) means one new class and SONGS_PROVIDER=<name>, nothing else.

A generator turns finished lyrics plus a style description into MP3 bytes. It raises MusicError for anything that
should go to the owner (missing key, refused text, quota, network)."""
import httpx

from ..config import Settings

ELEVEN_URL = "https://api.elevenlabs.io/v1/music"
ELEVEN_USD_PER_MINUTE = 0.15  # estimate from a third-party review (2026-12): the real cost is in the ElevenLabs account
MIN_AUDIO_BYTES = 10_000
MAX_PROMPT_CHARS = 4000


class MusicError(RuntimeError):
    pass


class MusicGenerator:
    """Interface. `render` blocks (the caller runs it in a background task)."""

    name = ""

    def configured(self, s: Settings) -> bool:
        raise NotImplementedError

    def render(self, s: Settings, *, lyrics: str, style_prompt: str, seconds: int,
               client: httpx.Client | None = None) -> bytes:
        raise NotImplementedError

    def cost_usd(self, seconds: int) -> float:
        return 0.0


def _looks_like_mp3(data: bytes) -> bool:
    return len(data) >= MIN_AUDIO_BYTES and (data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0))


class ElevenLabsMusic(MusicGenerator):
    name = "elevenlabs"

    def configured(self, s: Settings) -> bool:
        return bool(s.elevenlabs_api_key)

    def render(self, s: Settings, *, lyrics: str, style_prompt: str, seconds: int,
               client: httpx.Client | None = None) -> bytes:
        if not self.configured(s):
            raise MusicError("ELEVENLABS_API_KEY fehlt")
        prompt = f"{style_prompt}\n\nLyrics:\n{lyrics}"[:MAX_PROMPT_CHARS]
        body = {"prompt": prompt, "music_length_ms": max(10, min(seconds, 600)) * 1000, "model_id": s.elevenlabs_music_model}
        http = client or httpx.Client(timeout=300)
        try:
            r = http.post(ELEVEN_URL, params={"output_format": "mp3_44100_128"}, json=body,
                          headers={"xi-api-key": s.elevenlabs_api_key})
        except httpx.HTTPError as exc:
            raise MusicError(f"ElevenLabs nicht erreichbar: {type(exc).__name__}") from exc
        if r.status_code >= 400:
            raise MusicError(f"ElevenLabs HTTP {r.status_code}: {r.text[:300]}")
        if not _looks_like_mp3(r.content):
            raise MusicError("ElevenLabs lieferte keine MP3-Datei")
        return r.content

    def cost_usd(self, seconds: int) -> float:
        return round(seconds / 60 * ELEVEN_USD_PER_MINUTE, 4)


PROVIDERS: dict[str, type[MusicGenerator]] = {"elevenlabs": ElevenLabsMusic}


def get(s: Settings) -> MusicGenerator:
    cls = PROVIDERS.get(s.songs_provider)
    if cls is None:
        raise MusicError(f"Unbekannter SONGS_PROVIDER: {s.songs_provider!r} (möglich: {', '.join(PROVIDERS)})")
    return cls()
