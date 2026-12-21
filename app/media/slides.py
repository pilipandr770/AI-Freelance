"""Renders carousel slides (1080x1350 JPEG, Instagram 4:5) with Pillow.

The AI only paints pictures (cover scene, small motifs); all text, the layout and the AI label are set here,
so German text (umlauts, ß) is always exact. Every slide has its own layout, so a carousel reads like a story
instead of one template repeated:

    cover    full picture, big hook, "swipe" hint
    point    one step or idea: picture panel (or a big number) plus text
    chat     question and answer as speech bubbles (a prompt example)
    compare  "Lieber nicht" against "Besser so"
    list     short checklist
    big      one number, date or word very large, with what it means
    merke    one sentence to remember, on signal yellow
    cta      calm closing with Felix and the address
"""
import io
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

W, H = 1080, 1350
PAD = 84
TOP = 196                      # content starts below the header
BOTTOM = H - 150               # content ends above the progress bar and the AI label
STATIC = Path(__file__).resolve().parent.parent / "static"
FONT_HEAD = STATIC / "fonts" / "bricolage.woff2"
FONT_BODY = STATIC / "fonts" / "atkinson-hyperlegible-latin-400-normal.woff2"
FONT_BOLD = STATIC / "fonts" / "atkinson-hyperlegible-latin-700-normal.woff2"

INK = (20, 32, 58)
NAVY = (14, 22, 44)
COBALT = (43, 80, 232)
SIGNAL = (255, 201, 60)
MINT = (60, 201, 160)
PAPER = (238, 241, 250)
WHITE = (255, 255, 255)
MUTED_DARK = (196, 206, 232)   # body text on navy
MUTED_LIGHT = (62, 76, 108)    # body text on paper
AI_LABEL = "KI-generiert"
LAYOUTS = ("cover", "point", "chat", "compare", "list", "big", "merke", "cta")
Image.MAX_IMAGE_PIXELS = 40_000_000
# pictographs and symbols the fonts cannot draw (they would show as empty boxes)
_UNDRAWABLE = re.compile("[\U00010000-\U0010ffff\u2190-\u2bff\ufe0f\u200d]")


def _font(path: Path, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(path), size)
    if weight:
        try:  # Bricolage is a variable font
            font.set_variation_by_axes([weight] + [a["default"] for a in font.get_variation_axes()[1:]])
        except (OSError, AttributeError, ValueError):
            pass
    return font


def clean(text: str) -> str:
    return re.sub(r"[ \t]{2,}", " ", _UNDRAWABLE.sub("", text or "")).strip()


def wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for para in (text or "").split("\n"):
        line = ""
        for word in para.split():
            while draw.textlength(word, font=font) > width and len(word) > 4:  # one very long word
                cut = len(word) - 1
                while cut > 3 and draw.textlength(word[:cut] + "-", font=font) > width:
                    cut -= 1
                if line:
                    lines.append(line)
                    line = ""
                lines.append(word[:cut] + "-")
                word = word[cut:]
            trial = f"{line} {word}".strip()
            if draw.textlength(trial, font=font) <= width or not line:
                line = trial
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


class Block:
    """A text fitted into a box: the largest size (start→minimum) at which it fits; else cut with an ellipsis."""

    def __init__(self, draw, text: str, path: Path, start: int, minimum: int, width: int, height: int,
                 weight: int | None = None, leading: float = 1.3):
        size = start
        while True:
            font = _font(path, size, weight)
            lines = wrap(draw, text, font, width) if text else []
            step = int(size * leading)
            if weight and len(lines) > 1 and len(lines[-1]) < 8:  # no lonely last word in a headline
                narrow = width
                while narrow > width * 0.7 and len(lines[-1]) < 8:
                    narrow -= 30
                    lines = wrap(draw, text, font, narrow)
            whole = all(draw.textlength(w, font=font) <= width for w in (text or "").split())  # rather smaller than cut
            if (len(lines) * step <= height and whole) or size <= minimum:
                break
            size -= 2
        keep = max(1, height // step)
        if len(lines) > keep:
            lines = lines[:keep]
            lines[-1] = lines[-1].rstrip(" .,;:") + " …"
        self.font, self.lines, self.step = font, lines, step
        self.height = step * len(lines)

    def draw(self, d, x: int, y: int, fill, center: int | None = None) -> int:
        for line in self.lines:
            left = x if center is None else x + (center - d.textlength(line, font=self.font)) / 2
            d.text((left, y), line, font=self.font, fill=fill)
            y += self.step
        return y


def robot(d: ImageDraw.ImageDraw, x: int, y: int, size: int, *, head=NAVY, eyes=SIGNAL, stem=None,
          wink: bool = False) -> None:
    """Felix's head as in the logo, drawn as shapes so it is sharp at every size."""
    u = size / 100
    stem = stem or head
    d.rectangle((x + 47 * u, y + 8 * u, x + 53 * u, y + 26 * u), fill=stem)
    d.ellipse((x + 41 * u, y, x + 59 * u, y + 18 * u), fill=MINT)
    d.rounded_rectangle((x, y + 24 * u, x + 100 * u, y + 100 * u), radius=28 * u, fill=head)
    d.ellipse((x + 20 * u, y + 52 * u, x + 40 * u, y + 72 * u), fill=eyes)
    if wink:
        d.arc((x + 60 * u, y + 56 * u, x + 82 * u, y + 76 * u), 200, 340, fill=eyes, width=max(2, int(5 * u)))
    else:
        d.ellipse((x + 60 * u, y + 52 * u, x + 80 * u, y + 72 * u), fill=eyes)


def _arrow(d, x: int, y: int, fill, size: int = 34) -> None:
    w = max(4, size // 7)
    d.line((x, y, x + size, y), fill=fill, width=w)
    d.line((x + size * 0.55, y - size * 0.38, x + size, y, x + size * 0.55, y + size * 0.38), fill=fill, width=w,
           joint="curve")


def _header(d, fg, handle: str) -> None:
    robot(d, PAD, PAD - 14, 64, head=COBALT if fg == INK else WHITE, eyes=SIGNAL if fg == INK else NAVY, stem=fg)
    d.text((PAD + 84, PAD + 6), handle, font=_font(FONT_BOLD, 32), fill=fg)


def _footer(d, index: int, total: int, fg, ai_label: bool) -> None:
    if total > 1:  # progress: where you are in the story
        x, y = PAD, H - PAD - 6
        for i in range(1, total + 1):
            w = 46 if i == index else 16
            color = (SIGNAL if fg != INK else COBALT) if i == index else (fg if i < index else (150, 160, 190))
            d.rounded_rectangle((x, y, x + w, y + 12), radius=6, fill=color)
            x += w + 12
    if ai_label:  # AI Act Art. 50: visible label on the image itself
        lab = _font(FONT_BOLD, 26)
        tw = d.textlength(AI_LABEL, font=lab)
        bx, by = W - PAD - tw - 28, H - PAD - 16
        d.rounded_rectangle((bx, by - 8, bx + tw + 28, by + 38), radius=20, fill=SIGNAL if fg != INK else INK)
        d.text((bx + 14, by), AI_LABEL, font=lab, fill=INK if fg != INK else WHITE)


def _picture(raw: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(raw))
    img.load()
    return img.convert("RGB")


def _panel(img: Image.Image, art: Image.Image, box: tuple[int, int, int, int], radius: int = 44) -> None:
    x0, y0, x1, y1 = box
    fitted = ImageOps.fit(art, (x1 - x0, y1 - y0), Image.Resampling.LANCZOS)
    mask = Image.new("L", fitted.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, fitted.width - 1, fitted.height - 1), radius=radius, fill=255)
    img.paste(fitted, (x0, y0), mask)


def _cover(headline, body, art, _items, _number):
    if art is not None:
        img = ImageOps.fit(art, (W, H), Image.Resampling.LANCZOS)
        shade = Image.new("L", (1, H))
        for y in range(H):  # dark at the top for the header, dark at the bottom for the hook
            top = max(0.0, 1 - y / (H * 0.22))
            low = min(1.0, max(0.0, (y - H * 0.38) / (H * 0.4)))
            shade.putpixel((0, y), int(max(150 * top, 232 * low)))
        img = Image.composite(Image.new("RGB", (W, H), NAVY), img, shade.resize((W, H)))
    else:
        img = Image.new("RGB", (W, H), COBALT)
        d = ImageDraw.Draw(img)
        d.ellipse((W - 640, 90, W + 220, 950), fill=(58, 96, 244))
        robot(d, W - PAD - 420, 230, 420)
    d = ImageDraw.Draw(img)
    width = W - 2 * PAD
    head = Block(d, headline, FONT_HEAD, 118, 64, width, 500, weight=800, leading=1.04)
    sub = Block(d, body, FONT_BODY, 46, 34, width, 150)
    y = BOTTOM - 100 - sub.height - (28 if sub.lines else 0) - head.height
    d.rectangle((PAD, y - 40, PAD + 110, y - 28), fill=SIGNAL)
    y = head.draw(d, PAD, y, WHITE)
    if sub.lines:
        sub.draw(d, PAD, y + 28, MUTED_DARK)
    swipe = _font(FONT_BOLD, 34)
    tw = d.textlength("Weiter wischen", font=swipe)
    by = BOTTOM - 62
    d.rounded_rectangle((PAD, by, PAD + tw + 120, by + 66), radius=33, fill=WHITE)
    d.text((PAD + 30, by + 13), "Weiter wischen", font=swipe, fill=INK)
    _arrow(d, int(PAD + tw + 54), by + 33, COBALT)
    return img, WHITE


def _point(headline, body, art, _items, number):
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    width = W - 2 * PAD
    if art is not None:
        _panel(img, art, (PAD, TOP, W - PAD, TOP + 560))
        d = ImageDraw.Draw(img)
        if number:
            d.ellipse((PAD - 22, TOP + 490, PAD + 118, TOP + 630), fill=COBALT, outline=PAPER, width=10)
            f = _font(FONT_HEAD, 78, 800)
            d.text((PAD + 48, TOP + 560), str(number), font=f, fill=WHITE, anchor="mm")
        y = TOP + 660
    else:
        big = _font(FONT_HEAD, 330, 800)
        d.text((PAD - 8, TOP - 40), str(number or 1), font=big, fill=COBALT)
        d.ellipse((W - PAD - 250, TOP + 30, W - PAD, TOP + 280), fill=SIGNAL)
        robot(d, W - PAD - 195, TOP + 85, 140, stem=INK)
        y = TOP + 410
    head = Block(d, headline, FONT_HEAD, 78, 48, width, 180 if art is not None else 330, weight=750, leading=1.08)
    y = head.draw(d, PAD, y, INK) + 24
    size = 42 if art is not None else 50
    Block(d, body, FONT_BODY, size, 30, width, BOTTOM - y).draw(d, PAD, y, MUTED_LIGHT)
    return img, INK


def _bubble(d, text, y: int, *, mine: bool, height: int, who: str) -> int:
    width = 760
    block = Block(d, text, FONT_BODY, 44, 28, width - 72, height)
    bw = int(max(d.textlength(line, font=block.font) for line in block.lines or [""])) + 72
    bw = max(bw, 320)
    x = W - PAD - bw if mine else PAD
    d.text((x + 8 if not mine else W - PAD - 8, y), who, font=_font(FONT_BOLD, 30), fill=MUTED_DARK,
           anchor="ra" if mine else "la")
    y += 48
    bh = block.height + 56
    fill, fg = (COBALT, WHITE) if mine else (WHITE, INK)
    d.rounded_rectangle((x, y, x + bw, y + bh), radius=40, fill=fill)
    d.polygon([(x + bw - 70, y + bh - 4), (x + bw - 14, y + bh + 34), (x + bw - 24, y + bh - 40)] if mine else
              [(x + 70, y + bh - 4), (x + 14, y + bh + 34), (x + 24, y + bh - 40)], fill=fill)
    block.draw(d, x + 36, y + 26, fg)
    return y + bh


def _chat(headline, body, _art, items, _number):
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    head = Block(d, headline, FONT_HEAD, 72, 46, W - 2 * PAD, 180, weight=750, leading=1.08)
    y = head.draw(d, PAD, TOP, WHITE) + 40
    ask, answer = (items + ["", ""])[:2]
    room = (BOTTOM - y - 280 - (110 if body else 0)) // 2
    probe = sum(Block(d, t, FONT_BODY, 44, 28, 688, room).height for t in (ask, answer))
    y += max(0, (BOTTOM - y - probe - 340 - (110 if body else 0)) // 2)  # centre the dialogue
    y = _bubble(d, ask, y, mine=True, height=room, who="Sie") + 70
    y = _bubble(d, answer, y, mine=False, height=room, who="KI") + 60
    if body:
        Block(d, body, FONT_BODY, 38, 28, W - 2 * PAD, BOTTOM - y).draw(d, PAD, y, MUTED_DARK)
    return img, WHITE


def _compare(headline, body, _art, items, _number):
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    head = Block(d, headline, FONT_HEAD, 72, 46, W - 2 * PAD, 180, weight=750, leading=1.08)
    y = head.draw(d, PAD, TOP, INK) + 36
    bad, good = (items + ["", ""])[:2]
    room = (BOTTOM - y - 28 - (110 if body else 0)) // 2
    blocks = [Block(d, t, FONT_BODY, 50, 28, W - 2 * PAD - 80, room - 160) for t in (bad, good)]
    for block, label, fill, fg, mark, ok in ((blocks[0], "Lieber nicht", WHITE, INK, (214, 69, 69), False),
                                             (blocks[1], "Besser so", COBALT, WHITE, MINT, True)):
        card = min(room, block.height + 176)  # the card is as tall as its text needs
        d.rounded_rectangle((PAD, y, W - PAD, y + card), radius=40, fill=fill)
        cx, cy = PAD + 66, y + 64
        d.ellipse((cx - 30, cy - 30, cx + 30, cy + 30), fill=mark)
        if ok:
            d.line((cx - 15, cy + 1, cx - 4, cy + 13, cx + 16, cy - 11), fill=WHITE, width=8, joint="curve")
        else:
            d.line((cx - 12, cy - 12, cx + 12, cy + 12), fill=WHITE, width=8)
            d.line((cx - 12, cy + 12, cx + 12, cy - 12), fill=WHITE, width=8)
        d.text((cx + 50, cy), label, font=_font(FONT_BOLD, 34), fill=fg, anchor="lm")
        block.draw(d, PAD + 40, y + 122, fg)
        y += card + 28
    if body:
        Block(d, body, FONT_BODY, 38, 28, W - 2 * PAD, BOTTOM - y).draw(d, PAD, y + 6, MUTED_LIGHT)
    return img, INK


def _list(headline, body, _art, items, _number):
    img = Image.new("RGB", (W, H), COBALT)
    d = ImageDraw.Draw(img)
    head = Block(d, headline, FONT_HEAD, 76, 46, W - 2 * PAD, 260, weight=750, leading=1.08)
    y = head.draw(d, PAD, TOP, WHITE) + 40
    items = [i for i in items if i][:4] or [body]
    row = (BOTTOM - y - 20 * (len(items) - 1)) // len(items)
    row = min(row, 190)
    for text in items:
        d.rounded_rectangle((PAD, y, W - PAD, y + row), radius=34, fill=WHITE)
        cy = y + row // 2
        d.rounded_rectangle((PAD + 30, cy - 30, PAD + 90, cy + 30), radius=16, fill=SIGNAL)
        d.line((PAD + 45, cy + 1, PAD + 56, cy + 13, PAD + 76, cy - 11), fill=INK, width=8, joint="curve")
        block = Block(d, text, FONT_BODY, 42, 26, W - 2 * PAD - 150, row - 36)
        block.draw(d, PAD + 122, cy - block.height // 2 - 3, INK)
        y += row + 20
    return img, WHITE


def _big(headline, body, _art, items, _number):
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    width = W - 2 * PAD
    value = items[0] if items else ""
    size = 360
    while size > 90 and d.textlength(value, font=_font(FONT_HEAD, size, 800)) > width:
        size -= 10
    d.text((PAD - 4, TOP + 420), value, font=_font(FONT_HEAD, size, 800), fill=SIGNAL, anchor="ls")
    d.rectangle((PAD, TOP + 480, PAD + 110, TOP + 492), fill=COBALT)
    head = Block(d, headline, FONT_HEAD, 72, 46, width, 260, weight=750, leading=1.08)
    y = head.draw(d, PAD, TOP + 530, WHITE) + 24
    Block(d, body, FONT_BODY, 44, 30, width, BOTTOM - y).draw(d, PAD, y, MUTED_DARK)
    return img, WHITE


def _merke(headline, body, _art, _items, _number):
    img = Image.new("RGB", (W, H), SIGNAL)
    d = ImageDraw.Draw(img)
    for x in (PAD, PAD + 96):  # large quotation mark as two drops
        d.ellipse((x, TOP + 10, x + 74, TOP + 84), fill=INK)
        d.polygon([(x + 2, TOP + 52), (x + 70, TOP + 66), (x + 14, TOP + 150)], fill=INK)
    head = Block(d, headline, FONT_HEAD, 104, 56, W - 2 * PAD, 560, weight=800, leading=1.08)
    y = head.draw(d, PAD, TOP + 200, INK) + 36
    Block(d, body, FONT_BODY, 46, 30, W - 2 * PAD - 230, BOTTOM - y).draw(d, PAD, y, INK)
    robot(d, W - PAD - 190, BOTTOM - 200, 180, stem=INK, wink=True)
    return img, INK


def _cta(headline, body, art, _items, _number, address: str = ""):
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    d.ellipse((W // 2 - 270, TOP - 10, W // 2 + 270, TOP + 530), fill=COBALT)
    robot(d, W // 2 - 170, TOP + 70, 340, wink=True)
    width = W - 2 * PAD
    head = Block(d, headline, FONT_HEAD, 80, 48, width, 260, weight=750, leading=1.08)
    y = head.draw(d, PAD, TOP + 580, WHITE, center=width) + 20
    sub = Block(d, body, FONT_BODY, 40, 30, width, 130)
    y = sub.draw(d, PAD, y, MUTED_DARK, center=width) + 30
    if address:
        f = _font(FONT_BOLD, 36)
        tw = d.textlength(address, font=f)
        y = min(y, BOTTOM - 76)
        d.rounded_rectangle(((W - tw) / 2 - 40, y, (W + tw) / 2 + 40, y + 74), radius=37, fill=SIGNAL)
        d.text((W / 2, y + 37), address, font=f, fill=INK, anchor="mm")
    return img, WHITE


_RENDER = {"cover": _cover, "point": _point, "chat": _chat, "compare": _compare, "list": _list, "big": _big, "merke": _merke,
           "cta": _cta}


def render(headline: str, body: str = "", *, index: int = 1, total: int = 1, background: bytes | None = None,
           layout: str = "", items: list[str] | None = None, number: int = 0, address: str = "",
           handle: str = "Felix · KI-Agent", ai_label: bool = True, kicker: str = "") -> bytes:
    """`background` is the AI picture: full page on the cover, a panel on a `point` slide."""
    if layout not in _RENDER:
        layout = "cover" if index == 1 else "point"
    items = [clean(str(i)) for i in (items or []) if clean(str(i))]
    if (layout in ("chat", "compare") and len(items) < 2) or (layout in ("list", "big") and not items):
        layout = "point"
    art = _picture(background) if background else None
    args = (clean(headline), clean(body), art, items, number or (index - 1 if layout == "point" else 0))
    img, fg = _cta(*args, address=address) if layout == "cta" else _RENDER[layout](*args)
    d = ImageDraw.Draw(img)
    _header(d, fg, handle)
    if kicker and layout == "cover":  # what kind of post this is, top right
        label = clean(kicker)[:18]
        f = _font(FONT_BOLD, 30)
        tw = d.textlength(label, font=f)
        d.rounded_rectangle((W - PAD - tw - 44, PAD - 8, W - PAD, PAD + 48), radius=28, fill=SIGNAL)
        d.text((W - PAD - 22, PAD + 20), label, font=f, fill=INK, anchor="rm")
    _footer(d, index, total, fg, ai_label)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92, optimize=True, progressive=True)  # Instagram's API accepts only JPEG
    return out.getvalue()
