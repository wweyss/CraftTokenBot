"""Brand watermark of the free trial result: a calm semi-transparent «gptstudioai.ru» in the bottom-right corner.
The original file stays untouched on the server; the mark is drawn on a copy for every delivery (Pillow, no network)."""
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
    size = max(14, round(min(width, height) * 0.045))
    font = _font(size)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    box = draw.textbbox((0, 0), TEXT, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    pad = max(8, size // 2)
    x, y = width - tw - pad * 2, height - th - pad * 2
    # soft dark plate + light text: readable on any picture without shouting
    draw.rounded_rectangle((x - pad, y - pad // 2, x + tw + pad, y + th + pad), radius=pad, fill=(0, 0, 0, 78))
    draw.text((x - box[0], y - box[1]), TEXT, font=font, fill=(255, 255, 255, 190))
    out = Image.alpha_composite(base, layer)
    buffer = io.BytesIO()
    if fmt == "JPEG":
        out.convert("RGB").save(buffer, "JPEG", quality=90)
    elif fmt == "WEBP":
        out.save(buffer, "WEBP", quality=90)
    else:
        out.save(buffer, "PNG")
    return buffer.getvalue(), mime
