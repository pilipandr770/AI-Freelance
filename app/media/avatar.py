"""Profile pictures for Felix: Nano Banana paints a few avatar variants, the owner picks one.

The chosen variant becomes the website icon (favicon, apple-touch icon, header). Instagram, Threads and LinkedIn
offer no API for profile pictures, so Felix prepares sized files there and the owner uploads them by hand.
Felix says everywhere that he is an AI, so the avatar is always a non-human character, never a photo-like person.
"""
import io
import json
import re
import secrets
from pathlib import Path

from PIL import Image, ImageOps

from ..config import settings as default_settings
from . import gemini

MAX_VARIANTS = 4
MASTER = 1080
EXPORT_SIZES = {"1080": 1080, "400": 400}  # 1080: Instagram/Facebook/Threads upload, 400: X/LinkedIn
ICON_SIZES = {"favicon.png": 32, "favicon-192.png": 192, "apple-touch-icon.png": 180, "avatar.png": 512}
NAME_RE = re.compile(r"^v\d-[A-Za-z0-9_-]{6,32}\.png$")

RULES = (
    "This is a social media profile picture (avatar) for Felix, an AI freelancer who always says openly that he is "
    "an AI. Show one friendly NON-HUMAN character: a small robot mascot with a rounded square cobalt-blue head and "
    "two short vertical signal-yellow eye bars. It must clearly not be a photo of a human and must not resemble any "
    "real person, celebrity or existing brand mascot. Subject centered, filling about 70 % of the frame, simple solid "
    "or soft gradient background, still recognizable when cropped to a circle and shown at 40 pixels. "
    "Absolutely no text, letters, numbers, logos, watermarks or signatures. "
    "Palette: cobalt blue (#2B50E8), deep navy (#0E162C), signal yellow (#FFC93C), white."
)

STYLES = [
    "Flat vector illustration, bold clean shapes, subtle shadow, friendly smile.",
    "Soft 3D clay render, studio lighting, gentle curious expression.",
    "Minimal geometric badge style, thick outlines, calm confident look.",
    "Playful hand-drawn illustration, light paper texture, waving hand.",
]


class AvatarError(RuntimeError):
    pass


def media_dir(set_id: int, s=None) -> Path:
    return Path((s or default_settings).data_dir) / "media" / f"a{int(set_id)}"


def active_dir(s=None) -> Path:
    return Path((s or default_settings).data_dir) / "media" / "avatar"


def public_url(set_id: int, name: str, s=None) -> str:
    return f"{(s or default_settings).base_url}/media/a{int(set_id)}/{name}"


def square(raw: bytes, size: int) -> Image.Image:
    """Center-crop to a square and resize. Raises AvatarError for unreadable data."""
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception as exc:  # Pillow raises many types for broken data
        raise AvatarError("Bild nicht lesbar.") from exc
    img = ImageOps.exif_transpose(img).convert("RGB")
    return ImageOps.fit(img, (size, size), Image.LANCZOS)


def png_bytes(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def prompts(notes: str, count: int) -> list[str]:
    extra = f" Owner's wish: {notes.strip()[:500]}" if notes.strip() else ""
    return [f"Avatar for Felix. {STYLES[i % len(STYLES)]}{extra}" for i in range(count)]


def build(set_id: int, notes: str, count: int, s=None, *, paint=None) -> dict:
    """Paint `count` variants. Returns {variants:[{prompt, file}|{prompt, error}], cost}. `paint` is injectable."""
    s = s or default_settings
    count = max(1, min(int(count), MAX_VARIANTS))
    paint = paint or (lambda p: gemini.generate_image(p, s, aspect_ratio="1:1", rules=RULES))
    target = media_dir(set_id, s)
    target.mkdir(parents=True, exist_ok=True)
    variants, painted = [], 0
    for i, prompt in enumerate(prompts(notes, count), start=1):
        try:
            img = square(paint(prompt), MASTER)
        except (gemini.ImageError, AvatarError) as exc:  # one failed picture must not kill the set
            variants.append({"prompt": prompt, "error": str(exc)[:500]})
            continue
        painted += 1
        name = f"v{i}-{secrets.token_urlsafe(9)}.png"
        (target / name).write_bytes(png_bytes(img))
        variants.append({"prompt": prompt, "file": name})
    if not painted:
        raise AvatarError("Kein Bild erzeugt: " + "; ".join(v["error"] for v in variants)[:1500])
    usd = painted * s.gemini_image_usd
    cost = {"images": painted, "image_model": s.gemini_image_model, "image_cost_usd": round(usd, 4),
            "total_cost_eur": round(usd * s.usd_eur, 4)}
    return {"variants": variants, "cost": cost}


def files(avatar_set) -> list[str]:
    try:
        items = json.loads(avatar_set.variants_json or "[]")
    except ValueError:
        return []
    return [it["file"] for it in items if it.get("file")]


def export(set_id: int, name: str, size: int, s=None) -> bytes:
    path = media_dir(set_id, s) / name
    if not NAME_RE.match(name) or not path.is_file():
        raise AvatarError("Variante nicht gefunden.")
    return png_bytes(square(path.read_bytes(), size))


def activate(set_id: int, name: str, s=None) -> None:
    """Write the website icons from the chosen variant. Old icons are simply overwritten."""
    path = media_dir(set_id, s) / name
    if not NAME_RE.match(name) or not path.is_file():
        raise AvatarError("Variante nicht gefunden.")
    raw = path.read_bytes()
    out = active_dir(s)
    out.mkdir(parents=True, exist_ok=True)
    for fname, size in ICON_SIZES.items():
        tmp = out / f".{fname}.tmp"
        tmp.write_bytes(png_bytes(square(raw, size)))
        tmp.replace(out / fname)


def active_version(s=None) -> str:
    """Cache-busting stamp for the active icons, '' when Felix still uses the built-in logo."""
    path = active_dir(s) / "avatar.png"
    try:
        return str(int(path.stat().st_mtime))
    except OSError:
        return ""
