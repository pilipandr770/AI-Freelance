"""Felix's profile picture: Nano Banana paints variants from the logo, the owner picks one, Felix sets it where an
API allows it (website, Facebook page, X). Instagram, Threads and LinkedIn offer no API for profile pictures."""
import io
import re
import secrets
from pathlib import Path

from PIL import Image, ImageOps

from ..config import settings as default_settings
from . import gemini

SIZE = 1080
MAX_VARIANTS = 4
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}\.jpg$")
LOGO = Path(__file__).resolve().parent.parent / "static" / "felix-logo.png"
# Variants differ by style so the owner has a real choice
STYLES = [
    "flat vector illustration, bold simple shapes",
    "soft 3D render, glossy, friendly studio lighting",
    "minimal geometric badge, strong silhouette",
    "playful hand-drawn illustration with clean outlines",
]
RULES = (
    "Square profile picture (avatar) of Felix, a friendly AI robot character. Keep the character from the reference "
    "image recognizable: blue rounded head, dark visor, yellow eyes, small antenna. It must clearly be an "
    "illustrated robot, never a photo of a human, never photorealistic people. Centered, head and shoulders, plain or "
    "softly graded background in cobalt blue, deep navy or signal yellow. Must read well at 48 pixels. "
    "No text, no letters, no logos of other brands, no watermarks."
)


def avatar_dir(s=None) -> Path:
    return Path((s or default_settings).data_dir) / "media" / "avatars"


def public_url(name: str, s=None) -> str:
    return f"{(s or default_settings).base_url}/media/avatars/{name}"


def normalize(raw: bytes) -> bytes:
    """Square 1080x1080 JPEG, metadata stripped (Instagram/X/Facebook accept JPEG)."""
    img = Image.open(io.BytesIO(raw))
    img.load()
    img = ImageOps.fit(img.convert("RGB"), (SIZE, SIZE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92, optimize=True)
    return out.getvalue()


def paint_variant(index: int, occasion: str, s=None, *, paint=None) -> str:
    """Generate one variant, store it, return the file name. `paint(prompt, reference) -> bytes` is injectable."""
    s = s or default_settings
    style = STYLES[index % len(STYLES)]
    prompt = f"Style: {style}."
    if occasion.strip():
        prompt += f" Occasion (adapt clothing/props/background only, keep the character): {occasion.strip()[:300]}"
    reference = LOGO.read_bytes() if LOGO.exists() else None
    if paint is None:
        def paint(p, ref):
            return gemini.generate_image(p, s, aspect_ratio="1:1", reference=ref, rules=RULES)
    data = normalize(paint(prompt, reference))
    target = avatar_dir(s)
    target.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(12)}.jpg"
    (target / name).write_bytes(data)
    return name
