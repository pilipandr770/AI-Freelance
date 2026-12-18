"""Felix in 15 Sekunden – kurzer Vorstellungsfilm für die dunkle Startseite.

Gebaut mit den Werkzeugen von Cinetic Studio (MIT, github.com/Leonxlnx/cinetic):
stage.py für Zeitkurven und den H.264-Export. Alle Bilder sind hier im Code gezeichnet
(Felix-Kopf, Dokument, Prüfstempel), keine fremden Bilder, kein Ton.

Neu rendern (Python 3.10+, FFmpeg mit libx264):
    pip install numpy skia-python fonttools brotli
    python tools/film/felix_intro.py --cinetic PFAD/ZU/cinetic --out felix-intro-master.mp4
Danach die Web-Fassungen mit tools/film/encode_web.sh erzeugen.
"""
import argparse
import math
import sys
from pathlib import Path

import numpy as np
import skia

HERE = Path(__file__).resolve().parent
FONTS = HERE.parent.parent / "app" / "static" / "fonts"

W, H, FPS, SECONDS = 1920, 1080, 60, 14.4

# Farben der dunklen Startseite („Felix' Labor bei Nacht“)
NIGHT = 0xFF050D14
LAB = 0xFF0A2530
LAMP = 0xFF26C6B8
TEXT = 0xFFE9F2F3
TEXT_SOFT = 0xFFA4B9BF
COBALT = 0xFF2B50E8
COBALT_DEEP = 0xFF1C37B3
SIGNAL = 0xFFFFC93C
MINT = 0xFF3CCB9F
PAPER = 0xFFF4F8F9
SCREEN = 0xFF0B1620   # Felix' Bildschirm und dunkle Teile
METAL = 0xFF2A4652    # Ohren, Antenne
LINE = 0xFFD5DBE7
LINE_DARK = 0xFFB9C3D6
FOG = NIGHT
INK = TEXT
INK_SOFT = TEXT_SOFT

# Sätze: einer zur Zeit, oben mittig. (Start, Ende) in Sekunden.
LINES = [
    (0.35, 2.75, "Hallo, ich bin Felix."),
    (2.75, 5.0, "Eine KI. Kein Mensch."),
    (5.0, 7.7, "Ich erledige Aufträge."),
    (7.7, 10.5, "Ein Mensch prüft jede Arbeit."),
    (10.5, 12.2, "Fester Preis, offene Zahlen."),
]


def load_tools(cinetic: Path):
    sys.path.insert(0, str(cinetic / "skills" / "cinetic-studio" / "scripts"))
    import stage  # noqa: E402
    return stage


def _tag(name: str) -> int:
    return int.from_bytes(name.encode("ascii"), "big")


def font_from_woff2(name: str, weight: float | None = None, opsz: float | None = None) -> skia.Typeface:
    """Load the site's own woff2 (converted in memory), optionally at a variable weight/optical size."""
    import io
    from fontTools.ttLib import TTFont
    tt = TTFont(str(FONTS / name))
    tt.flavor = None
    buf = io.BytesIO()
    tt.save(buf)
    face = skia.Typeface.MakeFromData(skia.Data.MakeWithCopy(buf.getvalue()))
    coords = []
    if weight is not None:
        coords.append(skia.FontArguments.VariationPosition.Coordinate(_tag("wght"), weight))
    if opsz is not None:
        coords.append(skia.FontArguments.VariationPosition.Coordinate(_tag("opsz"), opsz))
    if coords:
        pos = skia.FontArguments.VariationPosition(skia.FontArguments.VariationPosition.Coordinates(coords))
        args = skia.FontArguments()
        args.setVariationDesignPosition(pos)
        face = face.makeClone(args)
    return face


class Film:
    def __init__(self, st):
        self.st = st
        self.display = font_from_woff2("bricolage.woff2", weight=640, opsz=96)
        self.display_bold = font_from_woff2("bricolage.woff2", weight=800, opsz=96)
        self.body = font_from_woff2("atkinson-hyperlegible-latin-700-normal.woff2")
        self.surface = skia.Surface.MakeRaster(skia.ImageInfo.Make(W, H, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType))

    # ------------------------------------------------------------------ helpers
    def backdrop(self, c, t):
        """Lamp light: a teal glow that comes on in the first second, plus a low lab floor tone."""
        on = self.st.arrive(t, 0.0, 0.9)
        glow = skia.Paint(AntiAlias=True)
        glow.setShader(skia.GradientShader.MakeRadial(
            (W * 0.5, H * 0.62), H * 0.75, [0x00000000 | (int(0x55 * on) << 24) | 0x26C6B8, 0x0026C6B8]))
        c.drawRect(skia.Rect.MakeWH(W, H), glow)
        floor = skia.Paint(AntiAlias=True)
        floor.setShader(skia.GradientShader.MakeLinear([(0, H * 0.7), (0, H)], [0x000A2530, 0xCC0A2530]))
        c.drawRect(skia.Rect.MakeWH(W, H), floor)

    def paint(self, color, alpha=1.0, stroke=0.0, cap=skia.Paint.kRound_Cap):
        p = skia.Paint(AntiAlias=True, Color=color)
        p.setAlphaf(max(0.0, min(1.0, alpha)) * p.getAlphaf())
        if stroke:
            p.setStyle(skia.Paint.kStroke_Style)
            p.setStrokeWidth(stroke)
            p.setStrokeCap(cap)
            p.setStrokeJoin(skia.Paint.kRound_Join)
        return p

    def text_center(self, c, text, cx, baseline, size, color, alpha=1.0, face=None):
        font = skia.Font(face or self.display, size)
        font.setSubpixel(True)
        font.setEdging(skia.Font.Edging.kAntiAlias)
        width = font.measureText(text)
        c.drawString(text, cx - width / 2, baseline, font, self.paint(color, alpha))
        return width

    # ------------------------------------------------------------------ Felix
    def felix(self, c, cx, cy, size, t, blink=0.0, look=0.0, smile=1.0):
        """Flat Felix head: cobalt shell, ink screen, yellow eyes and smile, antenna with signal dot."""
        s = size / 400.0
        c.save()
        c.translate(cx, cy)
        c.scale(s, s)
        # antenna
        c.drawLine(0, -200, 0, -262, self.paint(METAL, 1, 14))
        c.drawCircle(0, -272, 20 + 3 * math.sin(t * 6.0), self.paint(SIGNAL))
        # ears
        for side in (-1, 1):
            c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(side * 212 - 22, -60, 44, 120), 20, 20), self.paint(METAL))
        # shell with a deeper lower lip, like the site poster
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-200, -190, 400, 390), 96, 96), self.paint(COBALT_DEEP))
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-200, -200, 400, 376), 96, 96), self.paint(COBALT))
        # screen
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-156, -150, 312, 268), 64, 64), self.paint(SCREEN))
        # eyes (blink squashes the height)
        eye_h = 78 * (1 - 0.88 * blink)
        for side in (-1, 1):
            ex = side * 58 + look * 22
            c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(ex - 15, -62 - eye_h / 2, 30, eye_h), 15, 15), self.paint(SIGNAL))
        # smile
        path = skia.Path()
        path.moveTo(-48 + look * 16, 44)
        path.quadTo(look * 16, 44 + 34 * smile, 48 + look * 16, 44)
        c.drawPath(path, self.paint(SIGNAL, 1, 16))
        c.restore()

    # ------------------------------------------------------------------ document card
    def card(self, c, x, y, w, h, angle, written, checked, price, alpha=1.0):
        c.save()
        c.translate(x, y)
        c.rotate(angle)
        # soft shadow
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-w / 2 + 10, -h / 2 + 16, w, h), 26, 26), self.paint(0xFF000000, 0.35 * alpha))
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-w / 2, -h / 2, w, h), 26, 26), self.paint(PAPER, alpha))
        # heading bar
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-w / 2 + 34, -h / 2 + 38, w * 0.46, 22), 11, 11), self.paint(SCREEN, alpha))
        # written lines appear one after another
        rows = 6
        for i in range(rows):
            p = max(0.0, min(1.0, written * rows - i))
            if p <= 0:
                continue
            full = (w - 68) * (0.92 if i % 3 else 0.74)
            y0 = -h / 2 + 96 + i * 36
            c.drawLine(-w / 2 + 34, y0, -w / 2 + 34 + full * p, y0, self.paint(LINE if i % 2 else LINE_DARK, alpha, 12))
        # price tag
        if price > 0:
            tx, ty = w / 2 - 30, h / 2 - 34
            sc = self.st.settle(price, 0, 1)
            c.save()
            c.translate(tx, ty)
            c.scale(sc, sc)
            c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-150, -34, 150, 60), 30, 30), self.paint(SCREEN, alpha))
            self.text_center(c, "Festpreis", -75, 9, 26, SIGNAL, alpha, self.body)
            c.restore()
        # check mark by the human reviewer
        if checked > 0:
            r = 46
            cx, cy = w / 2 - 20, -h / 2 + 22
            sc = self.st.settle(min(1.0, checked * 1.6), 0, 1)
            c.save()
            c.translate(cx, cy)
            c.scale(sc, sc)
            c.drawCircle(0, 0, r, self.paint(SIGNAL, alpha))
            path = skia.Path()
            path.moveTo(-20, 2)
            path.lineTo(-6, 16)
            path.lineTo(22, -14)
            measure = skia.PathMeasure(path, False)
            seg = skia.Path()
            draw = max(0.0, min(1.0, (checked - 0.35) / 0.65))
            measure.getSegment(0, measure.getLength() * draw, seg, True)
            c.drawPath(seg, self.paint(SCREEN, alpha, 10))
            c.restore()
        c.restore()

    def mini_doc(self, c, x, y, scale, ang, alpha):
        """A small finished document with a green tick, orbiting Felix."""
        c.save()
        c.translate(x, y)
        c.rotate(8 * math.sin(ang * 1.3))
        c.scale(scale * alpha, scale * alpha)
        c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-48, -62, 96, 124), 12, 12), self.paint(PAPER))
        for r in range(3):
            c.drawLine(-30, -34 + r * 22, 30 - 14 * (r == 2), -34 + r * 22, self.paint(LINE, 1, 7))
        c.drawCircle(22, 38, 13, self.paint(MINT))
        c.restore()

    def person(self, c, x, y, size, alpha):
        """Reviewer: a simple yellow person icon (head and shoulders)."""
        c.save()
        c.translate(x, y)
        s = size / 200
        c.scale(s, s)
        c.drawCircle(0, 0, 100, self.paint(SIGNAL, alpha))
        c.drawCircle(0, -26, 30, self.paint(SCREEN, alpha))
        path = skia.Path()
        path.addRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-54, 14, 108, 70), 40, 40))
        c.save()
        c.clipPath(skia.Path().addCircle(0, 0, 100), doAntiAlias=True)
        c.drawPath(path, self.paint(SCREEN, alpha))
        c.restore()
        c.restore()

    # ------------------------------------------------------------------ scene
    def __call__(self, t, i):
        st = self.st
        c = self.surface.getCanvas()
        c.clear(NIGHT)
        self.backdrop(c, t)

        # --- one place to read: the current line, top center
        for a, b, text in LINES:
            if a - 0.4 <= t <= b + 0.4:
                inn = st.arrive(t, a, a + 0.32)
                out = st.travel(t, b - 0.18, b + 0.06) if b < 12.2 else st.travel(t, b - 0.2, b + 0.15)
                alpha = inn * (1 - out)
                if alpha > 0.001:
                    dy = 26 * (1 - inn) - 22 * out
                    self.text_center(c, text, W / 2, 216 + dy, 84, INK, alpha)

        # --- the yellow AI band (beat 2): sweeps across behind Felix
        band = st.travel(t, 2.75, 3.25) - st.travel(t, 4.75, 5.15)
        if band > 0.001:
            bw = W * band
            c.drawRect(skia.Rect.MakeXYWH(W / 2 - bw / 2, 560, bw, 210), self.paint(SIGNAL))
            badge = st.settle(t, 3.1, 3.7) * (1 - st.travel(t, 4.7, 5.0))
            if badge > 0.01:
                c.save()
                c.translate(1240, 470)
                c.scale(badge, badge)
                c.drawRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(-80, -46, 160, 92), 46, 46), self.paint(SCREEN))
                self.text_center(c, "KI", 0, 22, 62, SIGNAL, 1, self.display_bold)
                c.restore()

        # --- Felix position: center → left (work) → center (sign-off)
        fx = st.track(t, [(0.0, W / 2, 0), (4.85, W / 2, 0), (5.55, 560, 0), (12.05, 560, 0), (12.7, W / 2, 0)])
        fy = st.track(t, [(0.0, 690, 0), (12.05, 690, 0), (12.7, 680, 0)])
        pop = st.settle(t, 0.0, 0.7)
        size = 380 * pop * st.mix(1, 0.86, st.travel(t, 12.05, 12.7))
        blink = max(0.0, 1 - abs(t - 1.55) / 0.09) + max(0.0, 1 - abs(t - 9.1) / 0.09) + max(0.0, 1 - abs(t - 13.5) / 0.09)
        look = st.mix(0, 1, st.travel(t, 5.6, 5.9)) * (1 - st.travel(t, 11.9, 12.2))
        orbit = st.arrive(t, 0.45, 1.0) * (1 - st.travel(t, 2.6, 3.0))
        if orbit > 0.01:
            for k in range(3):
                ang = t * 1.35 + k * 2 * math.pi / 3
                ox, oy = fx + 400 * math.cos(ang), fy - 20 + 130 * math.sin(ang)
                if math.sin(ang) < 0:  # behind Felix
                    self.mini_doc(c, ox, oy, 1.3 + 0.3 * math.sin(ang), ang, orbit)
        if size > 1:
            self.felix(c, fx, fy, size, t, blink=min(blink, 1), look=look)
        if orbit > 0.01:
            for k in range(3):
                ang = t * 1.35 + k * 2 * math.pi / 3
                ox, oy = fx + 400 * math.cos(ang), fy - 20 + 130 * math.sin(ang)
                if math.sin(ang) >= 0:  # in front of Felix
                    self.mini_doc(c, ox, oy, 1.3 + 0.3 * math.sin(ang), ang, orbit)

        # --- the order card travels: in from the right → Felix writes → reviewer checks → price
        if 5.0 <= t <= 12.3:
            arrive_in = st.arrive(t, 5.0, 5.75)
            cx = st.track(t, [(5.0, W + 260, -900), (5.75, 1010, 0), (7.75, 1010, 0), (8.35, 1260, 0), (11.9, 1260, 0)])
            cy = 700 + 12 * math.sin(t * 2.2)
            angle = st.mix(9, -3, arrive_in) + st.mix(0, 5, st.travel(t, 7.75, 8.35)) * (1 - st.travel(t, 8.35, 8.8))
            written = st.phase(t, 5.9, 7.5)
            checked = st.phase(t, 8.9, 9.7)
            price = st.phase(t, 10.6, 11.2)
            gone = st.travel(t, 11.85, 12.25)
            alpha = 1 - gone
            # reviewer appears to the right during the check
            rv = st.settle(t, 7.8, 8.4) * (1 - st.travel(t, 10.3, 10.7))
            if rv > 0.01:
                self.person(c, 1610, 690, 190 * rv, 1)
            self.card(c, cx, cy + 40 * gone, 380, 470, angle, written, checked, price, alpha)
            # Felix's "pen": a cobalt beam from the eyes to the active line while writing
            if 5.9 <= t <= 7.5:
                row = min(5, int(written * 6))
                tx = cx - 190 + 34 + (380 - 68) * 0.8 * (written * 6 - row)
                ty = cy - 235 + 96 + row * 36
                beam = st.phase(t, 5.9, 6.1) * (1 - st.phase(t, 7.3, 7.5))
                c.drawLine(fx + 70, fy - 30, tx, ty, self.paint(LAMP, 0.45 * beam, 6))
                c.drawCircle(tx, ty, 10, self.paint(LAMP, beam))

        # --- sign-off: address + small claim, then a clean hold
        if t >= 12.4:
            a1 = st.arrive(t, 12.45, 12.85)
            a2 = st.arrive(t, 12.75, 13.15)
            self.text_center(c, "felix.andrii-it.de", W / 2, 216 + 22 * (1 - a1), 84, INK, a1)
            self.text_center(c, "KI-Freelancer im Experiment · jede Arbeit von einem Menschen geprüft",
                             W / 2, 952 + 16 * (1 - a2), 34, INK_SOFT, a2, self.body)

        img = self.surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)
        return np.ascontiguousarray(img[:, :, :3])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cinetic", required=True, type=Path, help="Pfad zu einem Checkout von github.com/Leonxlnx/cinetic")
    ap.add_argument("--out", default="felix-intro-master.mp4")
    ap.add_argument("--still", type=float, nargs="*", help="nur Standbilder zu diesen Sekunden (PNG)")
    args = ap.parse_args()
    st = load_tools(args.cinetic)
    film = Film(st)
    if args.still:
        for s in args.still:
            img = film(s, round(s * FPS))
            rgba = np.ascontiguousarray(np.dstack([img, np.full(img.shape[:2], 255, np.uint8)]))
            skia.Image.fromarray(rgba, colorType=skia.kRGBA_8888_ColorType).save(f"still-{s:05.2f}.png")
        return
    st.render(film, args.out, SECONDS, W, H, FPS, samples=2, threads=6)


if __name__ == "__main__":
    main()
