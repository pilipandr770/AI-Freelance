"""Renders carousel slides (1080x1350 JPEG, Instagram 4:5) with Pillow.

The AI only paints the background; headline, body text, logo, page number and the AI label are set here,
so German text (umlauts, ß) is always exact and every slide looks the same.
"""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 1080, 1350
PAD = 84
STATIC = Path(__file__).resolve().parent.parent / "static"
FONT_HEAD = STATIC / "fonts" / "bricolage.woff2"
FONT_BODY = STATIC / "fonts" / "atkinson-hyperlegible-latin-400-normal.woff2"
FONT_BOLD = STATIC / "fonts" / "atkinson-hyperlegible-latin-700-normal.woff2"
LOGO = STATIC / "felix-logo.png"

INK = (20, 32, 58)
NAVY = (14, 22, 44)
COBALT = (43, 80, 232)
SIGNAL = (255, 201, 60)
WHITE = (255, 255, 255)
AI_LABEL = "KI-generiert"
Image.MAX_IMAGE_PIXELS = 40_000_000


def _font(path: Path, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(path), size)
    if weight:
        try:  # Bricolage is a variable font
            font.set_variation_by_axes([weight] + [a["default"] for a in font.get_variation_axes()[1:]])
        except (OSError, AttributeError, ValueError):
            pass
    return font


def wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for para in (text or "").split("\n"):
        line = ""
        for word in para.split():
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return [ln for ln in lines if ln is not None]


def _fit(draw, text: str, path: Path, start: int, minimum: int, width: int, max_lines: int, weight=None):
    """Largest font size (start→minimum) at which the text fits into max_lines."""
    size = start
    while True:
        font = _font(path, size, weight)
        lines = wrap(draw, text, font, width)
        if len(lines) <= max_lines or size <= minimum:
            return font, lines[:max_lines + 2]
        size -= 4


def _background(bg: bytes | None) -> Image.Image:
    if bg:
        img = Image.open(io.BytesIO(bg))
        img.load()
        img = ImageOps.fit(img.convert("RGB"), (W, H), Image.Resampling.LANCZOS)
        # darken towards the bottom so white text stays readable (contrast)
        shade = Image.new("L", (1, H))
        for y in range(H):
            t = max(0.0, (y - H * 0.25) / (H * 0.75))
            shade.putpixel((0, y), int(40 + 200 * t))
        overlay = Image.new("RGB", (W, H), NAVY)
        return Image.composite(overlay, img, shade.resize((W, H)))
    img = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(img)
    d.ellipse((W - 520, -260, W + 260, 520), fill=COBALT)
    d.rectangle((0, H - 18, W, H), fill=SIGNAL)
    return img


def render(headline: str, body: str = "", *, index: int = 1, total: int = 1, background: bytes | None = None,
           handle: str = "Felix · KI-Agent", ai_label: bool = True) -> bytes:
    img = _background(background)
    d = ImageDraw.Draw(img)
    # header: logo + name, page counter
    x = PAD
    if LOGO.exists():
        logo = Image.open(LOGO).convert("RGBA")
        logo.thumbnail((72, 72))
        img.paste(logo, (PAD, PAD - 6), logo)
        x = PAD + logo.width + 18
    small = _font(FONT_BOLD, 34)
    d.text((x, PAD + 10), handle, font=small, fill=WHITE)
    if total > 1:
        counter = f"{index}/{total}"
        d.text((W - PAD - d.textlength(counter, font=small), PAD + 10), counter, font=small, fill=WHITE)

    width = W - 2 * PAD
    head_font, head_lines = _fit(d, headline, FONT_HEAD, 92, 56, width, 4, weight=750)
    body_font, body_lines = _fit(d, body, FONT_BODY, 44, 32, width, 8) if body else (None, [])
    head_h = int(head_font.size * 1.12) * len(head_lines)
    body_h = int(body_font.size * 1.35) * len(body_lines) if body_font else 0
    bottom = H - PAD - 70
    y = bottom - body_h - (36 if body_h else 0) - head_h
    y = max(y, PAD + 140)
    d.rectangle((PAD, y - 34, PAD + 96, y - 24), fill=SIGNAL)
    for line in head_lines:
        d.text((PAD, y), line, font=head_font, fill=WHITE)
        y += int(head_font.size * 1.12)
    if body_font:
        y += 36
        for line in body_lines:
            d.text((PAD, y), line, font=body_font, fill=(230, 235, 245))
            y += int(body_font.size * 1.35)
    if ai_label:  # AI Act Art. 50: visible label on the image itself
        lab = _font(FONT_BOLD, 26)
        tw = d.textlength(AI_LABEL, font=lab)
        bx, by = W - PAD - tw - 28, H - PAD - 34
        d.rounded_rectangle((bx, by - 8, bx + tw + 28, by + 38), radius=20, fill=SIGNAL)
        d.text((bx + 14, by), AI_LABEL, font=lab, fill=INK)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92, optimize=True, progressive=True)  # Instagram's API accepts only JPEG
    return out.getvalue()
