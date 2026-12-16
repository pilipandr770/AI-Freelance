"""Client image uploads. Every image is decoded and re-encoded with Pillow (strips metadata and anything that is
not pixels), scaled down and stored as WebP under DATA_DIR/orders/<order id>/img/."""
import io
import re
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from ..config import settings

MAX_FILES = 5
MAX_BYTES = 8 * 1024 * 1024
MAX_SIDE = 1600
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
Image.MAX_IMAGE_PIXELS = 40_000_000  # refuse decompression bombs


class UploadError(ValueError):
    pass


def order_dir(order_id: int) -> Path:
    return Path(settings.data_dir) / "orders" / str(int(order_id))


def safe_name(name: str, index: int) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", Path(name or "").stem.lower()).strip("-")[:40] or f"bild-{index}"
    return f"{index:02d}-{stem}.webp"


def process(raw: bytes, filename: str, index: int) -> tuple[str, bytes, tuple[int, int]]:
    if len(raw) > MAX_BYTES:
        raise UploadError(f"{filename}: Datei größer als 8 MB.")
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ALLOWED_FORMATS:
            raise UploadError(f"{filename}: nur JPG, PNG oder WebP.")
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise UploadError(f"{filename}: kein gültiges Bild.") from exc
    img = img.convert("RGBA") if img.mode in ("P", "LA", "RGBA") else img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "WEBP", quality=85)
    return safe_name(filename, index), out.getvalue(), img.size


def save_all(order_id: int, files: list[tuple[str, bytes]]) -> list[dict]:
    """files: (original filename, bytes). Returns [{name, width, height}] in upload order."""
    if len(files) > MAX_FILES:
        raise UploadError(f"Höchstens {MAX_FILES} Bilder.")
    processed = [process(raw, name, i + 1) for i, (name, raw) in enumerate(files)]
    target = order_dir(order_id) / "img"
    target.mkdir(parents=True, exist_ok=True)
    meta = []
    for name, data, (w, h) in processed:
        (target / name).write_bytes(data)
        meta.append({"name": name, "width": w, "height": h})
    return meta


def read(order_id: int, name: str) -> bytes | None:
    if not re.fullmatch(r"\d{2}-[a-z0-9-]+\.webp", name or ""):
        return None
    p = order_dir(order_id) / "img" / name
    return p.read_bytes() if p.is_file() else None
