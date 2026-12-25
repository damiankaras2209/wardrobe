"""Upload handling: validate, fix orientation, shrink, and write a full-size JPEG plus a thumbnail."""
import io
import uuid
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 80_000_000  # refuse decompression bombs
MAX_SIDE = 2000
THUMB_SIDE = 480


def save_upload(data: bytes, dest_dir: Path) -> tuple[str, str]:
    """Write the image into dest_dir and return (photo, thumb) file names. Raises ValueError."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise ValueError("That file is not a readable image.") from e

    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)

    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = uuid.uuid4().hex
    photo, thumb = f"{stem}.jpg", f"{stem}_t.webp"
    img.save(dest_dir / photo, "JPEG", quality=90)
    small = img.copy()
    small.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
    small.save(dest_dir / thumb, "WEBP", quality=80)
    return photo, thumb


def save_cutout(data: bytes, dest_dir: Path) -> str:
    """Store a transparent PNG produced by the worker. Returns the file name. Raises ValueError."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise ValueError("The result is not a readable image.") from e
    img = img.convert("RGBA")
    lo, hi = img.getchannel("A").getextrema()
    if hi < 64 or lo > 240:
        raise ValueError("No usable cutout. Select the garment or change the photo type.")
    # Fully transparent pixels should not retain background or face data.
    img.paste((0, 0, 0, 0), mask=img.getchannel("A").point(lambda x: 255 if x == 0 else 0))
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}_cut.png"
    img.save(dest_dir / name, "PNG", optimize=True)
    return name
