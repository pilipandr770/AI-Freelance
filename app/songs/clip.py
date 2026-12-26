"""Builds the simple video for a song: the customer's photos in turn under the music, an intro and an outro card,
a permanent "KI-generiert" label, optionally the lyrics on screen. Everything is drawn with Pillow and assembled by one
ffmpeg call on the server itself: photos never leave it (no third-party video service).

The singer is Felix (logo on the cards), not a face made from a customer photo: no lip-sync, no animated people.
The lyrics are timed by line count, not by the real singing (the music provider gives no timestamps), so they can
drift: that is why they are off by default (SONGS_VIDEO_LYRICS)."""
import io
import json
import re
import shutil
import threading
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from ..media import slides

W, H = 1280, 720
FPS = 25
INTRO_S, OUTRO_S = 4.0, 3.0
MIN_PHOTO_S = 3.0
AI_LABEL = "KI-generiert"
FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
SECTION_RE = re.compile(r"^\s*\[[^\]]*\]\s*$")


# Videos are built one at a time: a build peaked at ~800 MB of the app container's memory in a server test
_ONE_AT_A_TIME = threading.Lock()


class ClipError(RuntimeError):
    pass


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONTS:  # DejaVu covers Latin, Cyrillic and Turkish; the site font is Latin only
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return slides._font(slides.FONT_BOLD, size)


def audio_seconds(audio: Path) -> float:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(audio)],
                             capture_output=True, text=True, timeout=30, check=True).stdout
        return float(json.loads(out)["format"]["duration"])
    except (OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
        raise ClipError(f"Länge der Audiodatei nicht lesbar: {type(exc).__name__}") from exc


def lyric_cards(lyrics: str, per_card: int = 2) -> list[str]:
    lines = [ln.strip() for ln in lyrics.splitlines() if ln.strip() and not SECTION_RE.match(ln)]
    return ["\n".join(lines[i:i + per_card]) for i in range(0, len(lines), per_card)]


def _label(img: Image.Image) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    f = _font(20)
    w = d.textlength(AI_LABEL, font=f)
    d.rounded_rectangle((W - w - 52, H - 52, W - 16, H - 16), 10, fill=(0, 0, 0, 150))
    d.text((W - w - 34, H - 46), AI_LABEL, font=f, fill=(255, 255, 255, 235))


def _centered(d: ImageDraw.ImageDraw, text: str, font, y: int, fill, maxw: int = W - 160) -> int:
    for line in slides.wrap(d, text, font, maxw):
        d.text(((W - d.textlength(line, font=font)) / 2, y), line, font=font, fill=fill)
        y += int(font.size * 1.3)
    return y


def title_card(title: str, subtitle: str, hero: Image.Image | None = None) -> Image.Image:
    """Felix's logo above the title, or (with a hero) the comic singer, larger, on the left side of the card."""
    img = Image.new("RGB", (W, H), slides.NAVY)
    d = ImageDraw.Draw(img)
    if hero is not None:
        art = ImageOps.fit(hero.convert("RGB"), (440, 440))
        img.paste(art, (90, (H - 440) // 2))
        y = H // 2 - 110
        for text, font, color in ((title, _font(52), slides.WHITE), (subtitle, _font(30), slides.SIGNAL)):
            for line in slides.wrap(d, text, font, W - 640):
                d.text((590, y), line, font=font, fill=color)
                y += int(font.size * 1.3)
            y += 16
        _label(img)
        return img
    if slides.LOGO.is_file():
        logo = Image.open(slides.LOGO).convert("RGBA")
        logo.thumbnail((140, 140))
        img.paste(logo, ((W - logo.width) // 2, 130), logo)
    y = _centered(d, title, _font(60), 320, slides.WHITE)
    _centered(d, subtitle, _font(30), y + 20, slides.SIGNAL)
    _label(img)
    return img


def photo_card(photo: Image.Image, text: str = "") -> Image.Image:
    photo = ImageOps.exif_transpose(photo).convert("RGB")
    bg = ImageOps.fit(photo, (W, H)).filter(ImageFilter.GaussianBlur(28))
    bg = Image.blend(bg, Image.new("RGB", (W, H), (0, 0, 0)), 0.35)
    fg = ImageOps.contain(photo, (W - 80, H - (230 if text else 100)))
    bg.paste(fg, ((W - fg.width) // 2, 36 if text else (H - fg.height) // 2))
    if text:
        band = Image.new("RGBA", (W, 170), (0, 0, 0, 165))
        bg.paste(band, (0, H - 190), band)
        d = ImageDraw.Draw(bg)
        _centered(d, text, _font(36), H - 175, slides.WHITE, W - 200)
    _label(bg)
    return bg


def plan(total: float, n_photos: int, cards: list[str]) -> list[tuple[int | None, str, float]]:
    """(photo index or None for a card, lyric text, seconds). The photos share the time between intro and outro;
    with lyrics, each photo is shown for its share of the lyric cards."""
    body = max(total - INTRO_S - OUTRO_S, MIN_PHOTO_S * n_photos)
    steps: list[tuple[int | None, str, float]] = [(None, "intro", INTRO_S)]
    if cards:
        per = max(1, round(len(cards) / n_photos))
        slot = body / len(cards)
        for i, text in enumerate(cards):
            steps.append((min(i // per, n_photos - 1), text, slot))
    else:
        steps += [(i, "", body / n_photos) for i in range(n_photos)]
    steps.append((None, "outro", OUTRO_S))
    return steps


def build(photos: list[Path], audio: Path, out: Path, *, title: str, subtitle: str, lyrics: str = "",
          show_lyrics: bool = False, hero: Path | None = None) -> None:
    with _ONE_AT_A_TIME:
        _build(photos, audio, out, title=title, subtitle=subtitle, lyrics=lyrics, show_lyrics=show_lyrics, hero=hero)


def _build(photos: list[Path], audio: Path, out: Path, *, title: str, subtitle: str, lyrics: str = "",
           show_lyrics: bool = False, hero: Path | None = None) -> None:
    if not photos:
        raise ClipError("keine Fotos")
    if not shutil.which("ffmpeg"):
        raise ClipError("ffmpeg ist nicht installiert")
    total = audio_seconds(audio)
    steps = plan(total, len(photos), lyric_cards(lyrics) if show_lyrics else [])
    with tempfile.TemporaryDirectory(prefix="felix-clip-") as tmp:
        tmp_dir = Path(tmp)
        loaded = [Image.open(p) for p in photos]
        art = Image.open(hero) if hero else None
        lines = []
        for n, (idx, text, secs) in enumerate(steps):
            if idx is None:
                img = (title_card(title, subtitle, art) if text == "intro"
                       else title_card("Gesungen von einer KI", "Comic-Figur und Felix" if art else "Felix · felix-ki", art))
            else:
                img = photo_card(loaded[idx], text)
            f = tmp_dir / f"f{n:03d}.jpg"
            img.save(f, "JPEG", quality=88)
            lines += [f"file '{f}'", f"duration {secs:.3f}"]
        lines.append(f"file '{tmp_dir / f'f{len(steps) - 1:03d}.jpg'}'")  # concat demuxer: the last file needs repeating
        listing = tmp_dir / "list.txt"
        listing.write_text("\n".join(lines))
        out.parent.mkdir(parents=True, exist_ok=True)
        # One thread and a short look-ahead keep ffmpeg's memory low: the web app shares its container's memory limit
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-threads", "1", "-filter_threads", "1", "-f", "concat", "-safe", "0",
               "-i", str(listing), "-i", str(audio),
               "-vf", f"fps={FPS},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
               "-x264-params", "threads=1:lookahead-threads=1:rc-lookahead=5:sync-lookahead=0:ref=1:bframes=0",
               "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(out)]
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=True)
        except subprocess.CalledProcessError as exc:
            out.unlink(missing_ok=True)
            raise ClipError(f"ffmpeg: {exc.stderr[-300:]}") from exc
        except (OSError, subprocess.TimeoutExpired) as exc:
            out.unlink(missing_ok=True)
            raise ClipError(f"ffmpeg: {type(exc).__name__}") from exc
