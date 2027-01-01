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


# ---------------------------------------------------------------- designed slides (one layout per slide)
#
# Each slide has its own layout, so a swipe always shows something new while the brand stays the same:
# cover (picture + hook), big (one number or word), step, list, compare, quote, visual (picture card), cta.

PAPER = (246, 242, 232)
MIST = (222, 229, 250)
SCHEMES = {  # background, text, soft text, accent
    "navy": (NAVY, WHITE, (205, 214, 235), SIGNAL),
    "cobalt": (COBALT, WHITE, (226, 232, 255), SIGNAL),
    "paper": (PAPER, INK, (70, 80, 105), COBALT),
    "signal": (SIGNAL, NAVY, (40, 50, 80), COBALT),
}
LAYOUT_SCHEME = {"cover": "navy", "big": "navy", "step": "paper", "list": "cobalt", "compare": "paper",
                 "quote": "navy", "visual": "navy", "cta": "cobalt", "text": "paper"}
LAYOUTS = tuple(LAYOUT_SCHEME)


def _block(d, lines, font, x, y, fill, lead=1.25) -> int:
    for line in lines:
        d.text((x, y), line, font=font, fill=fill)
        y += int(font.size * lead)
    return y


def _height(lines, font, lead=1.25) -> int:
    return int(font.size * lead) * len(lines)


def _frame(img: Image.Image, scheme: str, index: int, total: int, handle: str, ai_label: bool, dark_bg: bool) -> None:
    """Header (logo, name), progress bar and the AI label: the same on every slide."""
    _, ink, soft, accent = SCHEMES[scheme]
    d = ImageDraw.Draw(img)
    x = PAD
    if LOGO.exists():
        logo = Image.open(LOGO).convert("RGBA")
        logo.thumbnail((64, 64))
        if scheme == "cobalt":  # the blue logo would vanish on blue
            d.rounded_rectangle((PAD - 6, PAD - 16, PAD + logo.width + 6, PAD - 4 + logo.height), radius=16, fill=NAVY)
        img.paste(logo, (PAD, PAD - 10), logo)
        x = PAD + logo.width + 16
    small = _font(FONT_BOLD, 30)
    d.text((x, PAD + 6), handle, font=small, fill=WHITE if dark_bg else ink)
    if total > 1:  # progress instead of "2/6": shows how much is left
        y, gap = H - 62, 10
        width = W - 2 * PAD - 240
        seg = (width - gap * (total - 1)) / total
        for i in range(total):
            x0 = PAD + i * (seg + gap)
            on = i < index
            d.rounded_rectangle((x0, y, x0 + seg, y + 8), radius=4,
                                fill=(accent if on else ((255, 255, 255) if dark_bg else (200, 200, 210))))
    if ai_label:  # AI Act Art. 50: visible label on the image itself
        lab = _font(FONT_BOLD, 24)
        tw = d.textlength(AI_LABEL, font=lab)
        bx, by = W - PAD - tw - 24, H - 80
        d.rounded_rectangle((bx, by, bx + tw + 24, by + 40), radius=20, fill=WHITE if scheme == "signal" else SIGNAL)
        d.text((bx + 12, by + 7), AI_LABEL, font=lab, fill=INK)


def _cover_bg(bg: bytes | None) -> Image.Image:
    if not bg:
        img = Image.new("RGB", (W, H), NAVY)
        d = ImageDraw.Draw(img)
        d.ellipse((W - 640, -320, W + 320, 640), fill=COBALT)
        d.ellipse((-260, H - 520, 380, H + 120), outline=SIGNAL, width=18)
        return img
    img = ImageOps.fit(Image.open(io.BytesIO(bg)).convert("RGB"), (W, H), Image.Resampling.LANCZOS)
    shade = Image.new("L", (1, H))
    for y in range(H):  # picture stays clear on top, text area below gets dark
        t = max(0.0, (y - H * 0.38) / (H * 0.62))
        shade.putpixel((0, y), int(min(235, 30 + 260 * t)))
    shade.putpixel((0, 0), 120)
    for y in range(1, 170):  # a little darker behind the header
        shade.putpixel((0, y), max(shade.getpixel((0, y)), int(110 * (1 - y / 170))))
    return Image.composite(Image.new("RGB", (W, H), NAVY), img, shade.resize((W, H)))


def _quote_bg(bg: bytes | None) -> Image.Image:
    """Quote slide: dark, never a flat colour field. With a picture it is laid under an even dark veil."""
    if not bg:
        img = Image.new("RGB", (W, H), NAVY)
        d = ImageDraw.Draw(img)
        d.ellipse((W - 380, -300, W + 300, 380), fill=COBALT)
        d.rectangle((0, 0, 18, H), fill=SIGNAL)
        return img
    img = ImageOps.fit(Image.open(io.BytesIO(bg)).convert("RGB"), (W, H), Image.Resampling.LANCZOS)
    return Image.blend(img, Image.new("RGB", (W, H), NAVY), 0.78)


def _pill(d, text, x, y, fill, ink, size=28) -> int:
    f = _font(FONT_BOLD, size)
    tw = d.textlength(text, font=f)
    d.rounded_rectangle((x, y, x + tw + 36, y + size + 22), radius=(size + 22) // 2, fill=fill)
    d.text((x + 18, y + 9), text, font=f, fill=ink)
    return int(x + tw + 36)


def _arrow(d, x, y, color, length=70) -> None:
    d.line((x, y, x + length, y), fill=color, width=7)
    d.polygon([(x + length + 4, y), (x + length - 22, y - 16), (x + length - 22, y + 16)], fill=color)


def _mark(d, x, y, good: bool, accent, ink) -> None:
    """A check in a filled circle, or a cross in an outlined one (no font glyphs needed)."""
    r = 24
    if good:
        d.ellipse((x, y, x + 2 * r, y + 2 * r), fill=accent)
        d.line([(x + 13, y + 25), (x + 21, y + 34), (x + 36, y + 15)], fill=ink, width=6, joint="curve")
    else:
        d.ellipse((x, y, x + 2 * r, y + 2 * r), outline=ink, width=4)
        d.line((x + 16, y + 16, x + 32, y + 32), fill=ink, width=5)
        d.line((x + 32, y + 16, x + 16, y + 32), fill=ink, width=5)


def _items(raw) -> list[tuple[bool, str]]:
    out = []
    for it in raw or []:
        text = str(it).strip()
        good = not text.startswith(("-", "–", "✗", "x "))
        text = text.lstrip("+-–✓✗• ").strip()
        if text:
            out.append((good, text))
    return out


def _logo(size: int) -> Image.Image | None:
    if not LOGO.exists():
        return None
    logo = Image.open(LOGO).convert("RGBA")
    return logo.resize((size, int(size * logo.height / logo.width)), Image.Resampling.LANCZOS)


def _content(layer, layout, slide, ink, soft, accent, index, background, url) -> int:
    """Draws the slide content from y=0 on a transparent layer and returns its height (the caller centres it)."""
    d = ImageDraw.Draw(layer)
    head, body = slide.get("headline", ""), slide.get("body", "")
    width = W - 2 * PAD
    y = 0
    if layout == "big":
        big = str(slide.get("big") or "").strip() or head
        bigf, _ = _fit(d, big, FONT_HEAD, 320, 120, width, 1, weight=800)
        box = d.textbbox((0, 0), big, font=bigf)
        d.text((PAD - 6 - box[0], -box[1]), big, font=bigf, fill=accent)
        y = box[3] - box[1] + 50
        d.rectangle((PAD, y, PAD + 120, y + 12), fill=ink)
        y += 60
        if big != head:
            hf, hl = _fit(d, head, FONT_HEAD, 84, 56, width, 3, weight=750)
            y = _block(d, hl, hf, PAD, y, ink, 1.1)
        if body:
            bf, bl = _fit(d, body, FONT_BODY, 46, 36, width, 5)
            y = _block(d, bl, bf, PAD, y + 30, soft, 1.35)
    elif layout == "step":
        num = str(slide.get("big") or "").strip()[:3] or str(max(1, index - 1))
        nf = _font(FONT_HEAD, 440, 800)
        box = d.textbbox((0, 0), num, font=nf)
        d.text((PAD - box[0], -box[1]), num, font=nf, fill=MIST, stroke_width=8, stroke_fill=accent)
        y = box[3] - box[1] + 70
        hf, hl = _fit(d, head, FONT_HEAD, 92, 60, width, 3, weight=750)
        y = _block(d, hl, hf, PAD, y, ink, 1.1)
        if body:
            bf, bl = _fit(d, body, FONT_BODY, 48, 36, width, 5)
            y = _block(d, bl, bf, PAD, y + 34, soft, 1.35)
    elif layout == "list":
        hf, hl = _fit(d, head, FONT_HEAD, 92, 60, width, 3, weight=750)
        y = _block(d, hl, hf, PAD, 0, ink, 1.1) + 64
        items = _items(slide.get("items"))[:5] or [(True, body)]
        f = _font(FONT_BODY, 52 if len(items) <= 3 else 46 if len(items) == 4 else 42)
        for good, text in items:
            lines = wrap(d, text, f, width - 90)[:3]
            _mark(d, PAD, y + int(f.size * 0.18), good, accent, NAVY if good else ink)
            y = _block(d, lines, f, PAD + 90, y, ink, 1.28) + 40
        y -= 40
    elif layout == "compare":
        hf, hl = _fit(d, head, FONT_HEAD, 88, 58, width, 2, weight=750)
        y = _block(d, hl, hf, PAD, 0, ink, 1.1) + 56
        col = (width - 28) // 2
        f, tf_size = _font(FONT_BODY, 40), 56
        sides = [slide.get(k) if isinstance(slide.get(k), dict) else {} for k in ("left", "right")]
        # measure both cards first, so they get the same height
        heights = []
        for side in sides:
            tf, tl = _fit(d, str(side.get("title") or ""), FONT_HEAD, tf_size, 40, col - 64, 2, weight=750)
            hh = 44 + _height(tl, tf, 1.1) + 30
            for _, text in _items(side.get("items"))[:4]:
                hh += _height(wrap(d, text, f, col - 64 - 40)[:4], f, 1.25) + 26
            heights.append(hh + 30)
        card_h = max(heights)
        for n, side in enumerate(sides):
            x = PAD + n * (col + 28)
            card_bg, card_ink, mark = (WHITE, INK, COBALT) if n == 0 else (NAVY, WHITE, SIGNAL)
            d.rounded_rectangle((x, y, x + col, y + card_h), radius=36, fill=card_bg)
            tf, tl = _fit(d, str(side.get("title") or ""), FONT_HEAD, tf_size, 40, col - 64, 2, weight=750)
            yy = _block(d, tl, tf, x + 32, y + 44, mark, 1.1) + 30
            for _, text in _items(side.get("items"))[:4]:
                d.ellipse((x + 32, yy + 14, x + 50, yy + 32), fill=mark)
                yy = _block(d, wrap(d, text, f, col - 64 - 40)[:4], f, x + 72, yy, card_ink, 1.25) + 26
        y += card_h
    elif layout == "quote":
        qf = _font(FONT_HEAD, 420, 800)
        box = d.textbbox((0, 0), "\u201c", font=qf)
        d.text((PAD - 10 - box[0], -box[1]), "\u201c", font=qf, fill=accent)
        y = box[3] - box[1] + 40
        tf, tl = _fit(d, head, FONT_HEAD, 96, 60, width, 6, weight=750)
        y = _block(d, tl, tf, PAD, y, ink, 1.12)
        if body:
            bf, bl = _fit(d, body, FONT_BOLD, 38, 30, width, 3)
            d.rectangle((PAD, y + 44, PAD + 70, y + 52), fill=ink)
            y = _block(d, bl, bf, PAD, y + 76, soft, 1.3)
    elif layout == "cta":
        logo = _logo(170)
        if logo:
            layer.paste(logo, (PAD, 0), logo)
            y = logo.height + 70
        hf, hl = _fit(d, head, FONT_HEAD, 100, 64, width, 3, weight=800)
        y = _block(d, hl, hf, PAD, y, ink, 1.06)
        if body:
            bf, bl = _fit(d, body, FONT_BODY, 46, 36, width, 4)
            y = _block(d, bl, bf, PAD, y + 34, soft, 1.35)
        y += 60
        x = _pill(d, "Speichern", PAD, y, SIGNAL, INK, 34)
        _pill(d, "Weiterleiten", x + 18, y, WHITE, INK, 34)
        y += 56
        if url:
            uf = _font(FONT_BOLD, 42)
            d.text((PAD, y + 60), url, font=uf, fill=ink)
            _arrow(d, PAD + int(d.textlength(url, font=uf)) + 24, y + 86, SIGNAL, 60)
            y += 120
    else:  # text: a calm slide for anything that fits no other layout
        d.rectangle((PAD, 0, PAD + 120, 14), fill=accent)
        hf, hl = _fit(d, head, FONT_HEAD, 96, 60, width, 4, weight=750)
        y = _block(d, hl, hf, PAD, 60, ink, 1.1)
        if body:
            bf, bl = _fit(d, body, FONT_BODY, 50, 36, width, 6)
            y = _block(d, bl, bf, PAD, y + 40, soft, 1.35)
    return y


def render_slide(slide: dict, *, index: int = 1, total: int = 1, background: bytes | None = None,
                 kicker: str = "", url: str = "", handle: str = "Felix · KI-Agent", ai_label: bool = True) -> bytes:
    layout = slide.get("layout") if slide.get("layout") in LAYOUTS else "text"
    if layout == "visual" and not background:
        layout = "text"  # never an empty picture frame: without a picture the slide is a normal text slide
    scheme = LAYOUT_SCHEME[layout]
    bg_col, ink, soft, accent = SCHEMES[scheme]
    head, body = slide.get("headline", ""), slide.get("body", "")
    width = W - 2 * PAD
    top, bottom = PAD + 110, H - 120
    img = (_cover_bg(background) if layout == "cover" else _quote_bg(background) if layout == "quote"
           else Image.new("RGB", (W, H), bg_col))
    d = ImageDraw.Draw(img)

    if layout == "cover":
        hf, hl = _fit(d, head, FONT_HEAD, 120, 72, width, 4, weight=800)
        bf, bl = _fit(d, body, FONT_BODY, 44, 34, width, 3) if body else (None, [])
        block = (76 if kicker else 0) + _height(hl, hf, 1.04) + (_height(bl, bf, 1.3) + 30 if bf else 0) + 96
        y = max(top + 300, bottom - block)
        if kicker:
            _pill(d, kicker.upper(), PAD, y, SIGNAL, INK)
            y += 76
        y = _block(d, hl, hf, PAD, y, WHITE, 1.04)
        if bf:
            y = _block(d, bl, bf, PAD, y + 30, (225, 231, 245), 1.3)
        cue = _font(FONT_BOLD, 34)
        d.text((PAD, y + 40), "Wischen", font=cue, fill=SIGNAL)
        _arrow(d, PAD + int(d.textlength("Wischen", font=cue)) + 20, y + 62, SIGNAL)
    elif layout == "visual":
        box = (PAD, top, W - PAD, top + 600)
        if background:
            pic = ImageOps.fit(Image.open(io.BytesIO(background)).convert("RGB"),
                               (box[2] - box[0], box[3] - box[1]), Image.Resampling.LANCZOS)
            mask = Image.new("L", pic.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, *pic.size), radius=40, fill=255)
            img.paste(pic, box[:2], mask)
        hf, hl = _fit(d, head, FONT_HEAD, 80, 54, width, 2, weight=750)
        y = _block(d, hl, hf, PAD, box[3] + 46, ink, 1.1)
        if body:  # never into the progress bar: as many lines as fit
            bf, bl = _fit(d, body, FONT_BODY, 40, 30, width, 3)
            room = max(1, (bottom - 10 - (y + 20)) // int(bf.size * 1.3))
            if len(bl) > room:
                bl = bl[:room]
                bl[-1] = bl[-1].rstrip(" ,.;:") + " …"
            _block(d, bl, bf, PAD, y + 20, soft, 1.3)
    else:  # everything else is drawn on a layer and centred in the free space
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        used = _content(layer, layout, slide, ink, soft, accent, index, background, url)
        y0 = top + max(0, (bottom - top - used) // 2 - 20)
        base = img.convert("RGBA")
        base.alpha_composite(layer, (0, int(y0)))
        img = base.convert("RGB")

    _frame(img, scheme, index, total, handle, ai_label, scheme in ("navy", "cobalt") or layout == "cover")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92, optimize=True, progressive=True)  # Instagram's API accepts only JPEG
    return out.getvalue()
