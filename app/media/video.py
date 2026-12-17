"""Finished videos (made by the owner in Google Flow/Veo etc.) that Felix publishes as Reels / video posts.

The file is stored on the data volume and served publicly under /media/v<id>/<random>.mp4: Meta and Threads fetch
it by URL. Only MP4/MOV (ISO base media) is accepted, with a size cap; the content is never executed or unpacked."""
import re
import secrets
from pathlib import Path

from ..config import settings as default_settings

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}\.mp4$")
CHUNK = 1024 * 1024


class VideoError(Exception):
    pass


def video_dir(video_id: int, s=None) -> Path:
    return Path((s or default_settings).data_dir) / "media" / f"v{int(video_id)}"


def public_url(video_id: int, name: str, s=None) -> str:
    return f"{(s or default_settings).base_url}/media/v{int(video_id)}/{name}"


def looks_like_video(head: bytes) -> bool:
    """MP4/MOV files start with a box header: 4 bytes size, then "ftyp" (or "moov"/"mdat"/"free" in odd muxers)."""
    return len(head) >= 12 and head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide")


def save(video_id: int, upload, s=None) -> tuple[str, int]:
    """Stream an uploaded file (starlette UploadFile) to disk. Returns (file name, size in bytes)."""
    s = s or default_settings
    limit = int(s.video_max_mb) * 1024 * 1024
    target = video_dir(video_id, s)
    target.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(12)}.mp4"
    path = target / name
    size = 0
    try:
        with path.open("wb") as out:
            first = True
            while True:
                chunk = upload.file.read(CHUNK)
                if not chunk:
                    break
                if first:
                    if not looks_like_video(chunk[:12]):
                        raise VideoError("Das ist keine MP4/MOV-Videodatei.")
                    first = False
                size += len(chunk)
                if size > limit:
                    raise VideoError(f"Die Datei ist größer als {s.video_max_mb} MB.")
                out.write(chunk)
        if size == 0:
            raise VideoError("Die Datei ist leer.")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return name, size
