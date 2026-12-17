"""Repeated diagonal branding on delivered copies of free trial images."""
import io

from PIL import Image, ImageDraw, ImageFont

TEXT = "gptstudioai.ru"
FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


def _font(size):
    for name in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf", "DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def apply(data: bytes, mime: str):
    """-> (bytes, mime) of the watermarked copy; raises ValueError for anything that is not a PNG / JPEG / WEBP image."""
    fmt = FORMATS.get(mime)
    if fmt is None:
        raise ValueError("not an image")
    with Image.open(io.BytesIO(data)) as source:
        source.load()
        base = source.convert("RGBA")
    width, height = base.size
    size = max(8, round(min(width, height) * 0.036))
    font = _font(size)
    left, top, right, bottom = font.getbbox(TEXT)
    pad = max(2, size // 6)
    tile = Image.new("RGBA", (right - left + 2 * pad, bottom - top + 2 * pad))
    draw = ImageDraw.Draw(tile)
    draw.text((pad - left, pad - top), TEXT, font=font, fill=(255, 255, 255, 96),
              stroke_width=max(1, size // 28), stroke_fill=(0, 0, 0, 28))
    tile = tile.rotate(40, resample=Image.Resampling.BICUBIC, expand=True)
    # Anchor a complete mark in the centre and stagger adjacent rows.
    step_x, step_y = tile.width + size * 4, max(1, round(tile.height * 0.87))
    cx, cy = (width - tile.width) // 2, (height - tile.height) // 2
    for row in range(-height // step_y - 1, height // step_y + 2):
        y = cy + row * step_y
        if y >= height or y + tile.height <= 0:
            continue
        x = (cx + (row % 2) * (step_x // 2)) % step_x - step_x
        while x < width:
            if x + tile.width > 0:
                base.alpha_composite(tile, (x, y))
            x += step_x
    out = base
    buffer = io.BytesIO()
    if fmt == "JPEG":
        out.convert("RGB").save(buffer, "JPEG", quality=90)
    elif fmt == "WEBP":
        out.save(buffer, "WEBP", quality=90)
    else:
        out.save(buffer, "PNG")
    return buffer.getvalue(), mime
