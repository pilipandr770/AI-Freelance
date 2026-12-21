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


# Humanoid android: clearly artificial at a glance, but not a cartoon. Style references only in words; no real face
# (e.g. the owner's photo) is sent to the model.
ANDROID_STYLES = [
    "dark cinematic digital painting: hooded android, glowing teal eyes, flowing luminous light filaments on black",
    "sleek android, one half of the face translucent with visible glowing cobalt circuitry, strong rim light",
    "neon-lit android portrait, synthetic skin seams, luminous signal-yellow eyes, deep navy background",
    "stylized semi-realistic android, brushed-metal jawline and temples, hair made of fine light threads",
]
ANDROID_RULES = (
    "Square profile picture (avatar) of Felix, an AI agent shown as a humanoid android who looks about 25 to 30 years "
    "old. It must be obviously artificial at first glance, even at 48 pixels: glowing eyes and visible circuitry, "
    "metal or synthetic seams covering at least a third of the face. Stylized digital art, not a photograph. "
    "An invented face that does not resemble any real or famous person. Friendly, confident, approachable "
    "expression. High contrast and eye-catching in a social feed, centered head and shoulders, dark background with "
    "cobalt, teal or signal-yellow light. No text, no letters, no logos, no watermarks."
)
CURRENT_RULES = (
    "Square profile picture (avatar). Keep the character from the reference image exactly recognizable (same face, "
    "same style, same colours); change only what the occasion asks for. It stays obviously an AI/android, never a "
    "photo of a real human. No text, no letters, no logos, no watermarks."
)
FIGURES = ("robot", "android", "current")
SITE_AVATAR = "site_avatar"  # settings key: the picture the owner chose for the website


def site_avatar_bytes(s=None) -> bytes | None:
    """Felix's chosen picture, used as the reference so he looks the same in every post. None if none is set."""
    from ..db import SessionLocal
    from ..models import Setting
    with SessionLocal() as db:
        row = db.get(Setting, SITE_AVATAR)
    name = row.value if row else ""
    path = avatar_dir(s) / name if NAME_RE.match(name or "") else None
    return path.read_bytes() if path is not None and path.is_file() else None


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


def paint_variant(index: int, occasion: str, s=None, *, paint=None, figure: str = "robot",
                  current: bytes | None = None) -> str:
    """Generate one variant, store it, return the file name. `paint(prompt, reference) -> bytes` is injectable.
    figure: robot (from the logo) | android (humanoid, clearly artificial) | current (keep the chosen avatar)."""
    s = s or default_settings
    if figure == "current" and current:
        prompt, reference, rules, mime = "Same character, new variant.", current, CURRENT_RULES, "image/jpeg"
    elif figure == "android":
        prompt, reference, rules, mime = f"Style: {ANDROID_STYLES[index % len(ANDROID_STYLES)]}.", None, ANDROID_RULES, ""
    else:
        prompt, rules, mime = f"Style: {STYLES[index % len(STYLES)]}.", RULES, "image/png"
        reference = LOGO.read_bytes() if LOGO.exists() else None
    if occasion.strip():
        prompt += f" Occasion (adapt clothing/props/background only, keep the character): {occasion.strip()[:300]}"
    if paint is None:
        def paint(p, ref):
            return gemini.generate_image(p, s, aspect_ratio="1:1", reference=ref, rules=rules,
                                         reference_mime=mime or "image/png")
    data = normalize(paint(prompt, reference))
    target = avatar_dir(s)
    target.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(12)}.jpg"
    (target / name).write_bytes(data)
    return name
