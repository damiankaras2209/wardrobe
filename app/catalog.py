"""Reversible catalog images derived from the immutable, transparent cutout."""
import io
import re
from threading import BoundedSemaphore

from PIL import Image, ImageChops, ImageFilter, ImageOps
from starlette.exceptions import HTTPException
from starlette.responses import Response

from . import db

FINISHES = ("original", "studio", "pressed")
# Limit concurrent decoding and filtering on small self-hosted devices.
_SLOTS = BoundedSemaphore(2)


def soften_creases(cut, finish):
    """Reduce mid-scale luminance ridges while keeping fine texture and hard boundaries."""
    if finish == "original":
        return cut
    sample = cut.copy()
    sample.thumbnail((900, 900), Image.Resampling.LANCZOS)
    side = max(sample.size)
    alpha = sample.getchannel("A")
    luminance = sample.convert("L")
    # Blur premultiplied samples so the transparent surround adds no dark fringe.
    weighted = Image.merge("LA", (luminance, alpha)).convert("La")

    def illumination(radius):
        return weighted.filter(ImageFilter.GaussianBlur(radius)).convert("LA").getchannel("L")

    strong = finish == "pressed"
    fine = illumination(max(.65, side * .0016))
    broad = illumination(max(3, side * (.043 if strong else .024)))
    delta = ImageChops.subtract(broad, fine, offset=128)
    # A crease changes shading gradually. Strong local contrast is more likely a
    # seam, print or trim. Taper correction there, and at very large deviations.
    contrast = ImageChops.subtract(luminance.filter(ImageFilter.MaxFilter(3)),
                                   luminance.filter(ImageFilter.MinFilter(3)))
    protect = contrast.point(lambda v: max(0, min(255, (v - 14) * 7)))
    protect = ImageChops.lighter(protect, protect.filter(ImageFilter.GaussianBlur(max(1, side * .002))))
    strength = .88 if strong else .56

    def correction(value):
        diff = value - 128
        weight = max(0, min(1, (80 - abs(diff)) / 42))
        return 128 + round(strength * weight * diff)

    adjusted = delta.point(correction)
    field = Image.composite(Image.new("L", sample.size, 128), adjusted, protect)
    if field.size != cut.size:
        field = field.resize(cut.size, Image.Resampling.BILINEAR)
    # Apply the same offset to each channel. Keep the original pixels around
    # transparent edges and retain the original mask for outfit composition.
    field = Image.composite(field, Image.new("L", cut.size, 128), cut.getchannel("A"))
    rgb = [ImageChops.add(channel, field, offset=-128) for channel in cut.split()[:3]]
    return Image.merge("RGBA", (*rgb, cut.getchannel("A")))


def product_photo(cut):
    """Center the visible garment in a 4:5 frame with a soft, offset studio shadow."""
    canvas = Image.new("RGB", (1200, 1500), "white")
    subject = cut.crop(cut.getchannel("A").getbbox())
    subject = ImageOps.contain(subject, (1010, 1260), Image.Resampling.LANCZOS)
    x, y = (1200 - subject.width) // 2, (1500 - subject.height) // 2 - 8
    alpha = subject.getchannel("A")
    shadow = Image.new("L", canvas.size)
    shadow.paste(alpha, (x + 5, y + 18))
    shadow = shadow.filter(ImageFilter.GaussianBlur(19)).point(lambda v: round(v * .15))
    canvas.paste((36, 39, 45), (0, 0, *canvas.size), shadow)
    canvas.paste(subject, (x, y), alpha)
    return canvas


def catalog_image(request):
    p = request.path_params
    finish, variant, name = p["finish"], p["variant"], p["name"]
    if (p["bucket"] not in ("items", "imports") or finish not in FINISHES
            or variant not in ("preview", "product", "transparent")
            or not re.fullmatch(r"[a-f0-9]{32}_cut[.]png", name)):
        raise HTTPException(404, "Unknown catalog image.")
    path = db.files_dir() / str(p["pid"]) / p["bucket"] / name
    with _SLOTS:
        try:
            with Image.open(path) as source:
                if variant == "preview":
                    source.thumbnail((720, 720), Image.Resampling.LANCZOS)
                result = soften_creases(source.convert("RGBA"), finish)
        except FileNotFoundError:
            raise HTTPException(404, "Cutout no longer available.")
        if variant == "product":
            result = product_photo(result)
        output = io.BytesIO()
        result.save(output, "PNG", compress_level=3)
    # Cutout names change whenever the worker replaces a result.
    return Response(output.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=86400, immutable"})
