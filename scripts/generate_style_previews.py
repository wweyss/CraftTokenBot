"""Draws the composer «Стили» / scenario thumbnails into static/styles/<id>.webp (256x256).

    python scripts/generate_style_previews.py                # procedural drawings, no network, deterministic (fixed seed)
    python scripts/generate_style_previews.py --kie          # DRY RUN: prints the plan and the cost, calls nothing
    python scripts/generate_style_previews.py --kie --yes    # ONE-TIME paid run: real samples from Kie.ai (Seedream 5.5, 1.5K tier, $0.018/image)

The ids match WebPlatform.ENHANCE_STYLES and the STYLES table in app.html. Two flagship cards — "anime" and "rmbg" ("Удалить фон") — are a local
GPT Studio mascot cameo composited from brand/dora_ref.webp (no network call, no cost). The remaining cards each get their own diverse scene
(portrait, product shot, architecture, 3D) through the cheapest verified Kie text-to-image model (kie_client.KNOWN_IMAGE_ROUTES["seedream55"],
1.5K tier, $0.018/image — see docs/PROVIDER_COSTS.md). The paid mode reads KIE_API_KEY from the environment (or, when it is not set, from the
repo-root .env without printing it), renders one square sample per style and overwrites static/styles/<id>.webp only after the image was
downloaded. `--only anime,neon` limits the run to some styles; `--proxy URL` (or HTTPS_PROXY) sends the requests through the explicit Xray proxy.
"""
import argparse
import io
import json
import math
import os
import random
import sys
import time
import urllib.request

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import kie_client  # noqa: E402  (repo root on sys.path above; gives the verified route + payload schema, no extra network import)

S = 256
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static", "styles")
BRAND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "brand")
DORA_REF = os.path.join(BRAND_DIR, "dora_ref.webp")


def vgrad(top, bottom):
    g = Image.linear_gradient("L").resize((S, S))
    return Image.composite(Image.new("RGB", (S, S), bottom), Image.new("RGB", (S, S), top), g)


def rgrad(center, edge, cx=.5, cy=.5, r=.75):
    m = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(m)
    for i in range(48, 0, -1):
        k = i / 48
        rr = r * S * k
        d.ellipse((cx * S - rr, cy * S - rr, cx * S + rr, cy * S + rr), fill=int(255 * (1 - k) ** 1.3))
    return Image.composite(Image.new("RGB", (S, S), center), Image.new("RGB", (S, S), edge), m)


def grain(img, amount=.35):
    n = ImageOps.autocontrast(Image.effect_noise((S, S), 70).convert("L")).convert("RGB")
    return Image.blend(img, ImageChops.overlay(img, n), amount)


def glow(img, radius=8, k=1.0):
    b = img.filter(ImageFilter.GaussianBlur(radius)).point(lambda v: int(min(255, v * k)))
    return ImageChops.screen(img, b)


def vignette(img, k=.55):
    m = Image.new("L", (S, S), 255)
    d = ImageDraw.Draw(m)
    for i in range(40):
        t = i / 40
        pad = -S * .35 * (1 - t)
        d.ellipse((pad, pad, S - pad, S - pad), fill=int(255 - 255 * k * (1 - t)))
    m = m.filter(ImageFilter.GaussianBlur(14))
    return Image.composite(img, Image.new("RGB", (S, S), (0, 0, 0)), m)


def ridge(d, base, amp, color, seed, step=8, freq=.035):
    rnd = random.Random(seed)
    ph = [rnd.random() * 6.28 for _ in range(3)]
    pts = [(0, S)]
    for x in range(0, S + step, step):
        y = base - amp * (.55 * math.sin(x * freq + ph[0]) + .3 * math.sin(x * freq * 2.3 + ph[1]) + .15 * math.sin(x * freq * 5 + ph[2]))
        pts.append((x, y))
    pts.append((S, S))
    d.polygon(pts, fill=color)


def photoreal():
    im = vgrad((250, 196, 120), (255, 232, 190))
    d = ImageDraw.Draw(im)
    d.ellipse((150, 96, 190, 136), fill=(255, 250, 225))
    im = glow(im, 18, 1.1)
    d = ImageDraw.Draw(im)
    for i, (b, a, c) in enumerate([(150, 40, (190, 150, 130)), (170, 36, (140, 110, 110)), (192, 30, (92, 76, 88)), (222, 20, (44, 38, 50))]):
        ridge(d, b, a, c, 7 + i)
    im = im.filter(ImageFilter.GaussianBlur(.6))
    return grain(vignette(im, .35), .25)


def cinema():
    im = vgrad((12, 52, 74), (232, 140, 72))
    d = ImageDraw.Draw(im)
    d.ellipse((98, 118, 158, 178), fill=(255, 214, 150))
    im = glow(im, 14, 1.2)
    d = ImageDraw.Draw(im)
    ridge(d, 190, 22, (8, 14, 22), 3)
    d.ellipse((120, 150, 132, 164), fill=(4, 6, 10))
    d.polygon([(115, 190), (122, 162), (130, 162), (137, 190)], fill=(4, 6, 10))
    streak = Image.new("RGB", (S, S), (0, 0, 0))
    ImageDraw.Draw(streak).rectangle((0, 140, S, 144), fill=(120, 190, 255))
    im = ImageChops.screen(im, streak.filter(ImageFilter.GaussianBlur(5)))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, S, 34), fill=(0, 0, 0))
    d.rectangle((0, S - 34, S, S), fill=(0, 0, 0))
    return grain(im, .15)


def anime():
    im = vgrad((70, 140, 255), (190, 230, 255))
    d = ImageDraw.Draw(im)
    for cx, cy, r in [(60, 70, 26), (88, 62, 34), (120, 74, 24), (190, 50, 22), (214, 58, 16)]:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 255, 255))
    d.ellipse((150, 100, 210, 160), fill=(255, 236, 160), outline=(255, 190, 90), width=3)
    rnd = random.Random(5)
    x = 0
    while x < S:
        w = rnd.randint(14, 30)
        h = rnd.randint(50, 110)
        d.rectangle((x, S - 40 - h, x + w, S), fill=(50, 52, 110), outline=(24, 24, 60), width=2)
        for wy in range(S - 40 - h + 8, S - 44, 14):
            d.rectangle((x + 4, wy, x + 8, wy + 5), fill=(255, 222, 120))
        x += w
    d.rectangle((0, S - 40, S, S), fill=(34, 36, 82), outline=(18, 18, 48), width=2)
    for sx, sy in [(40, 30), (214, 110), (28, 128)]:
        d.polygon([(sx, sy - 8), (sx + 2, sy - 2), (sx + 8, sy), (sx + 2, sy + 2), (sx, sy + 8), (sx - 2, sy + 2), (sx - 8, sy), (sx - 2, sy - 2)], fill=(255, 255, 255))
    return im


def render3d():
    im = rgrad((255, 224, 236), (178, 200, 255), .5, .35, .9)
    sh = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sh).ellipse((56, 196, 200, 232), fill=110)
    im = Image.composite(Image.new("RGB", (S, S), (90, 80, 150)), im, sh.filter(ImageFilter.GaussianBlur(10)))
    body = rgrad((255, 214, 120), (240, 110, 60), .38, .3, .8)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse((60, 52, 196, 210), fill=255)
    im = Image.composite(body, im, mask.filter(ImageFilter.GaussianBlur(.8)))
    d = ImageDraw.Draw(im)
    for ex in (104, 152):
        d.ellipse((ex - 15, 108, ex + 15, 146), fill=(255, 255, 255))
        d.ellipse((ex - 7, 118, ex + 7, 142), fill=(30, 26, 50))
        d.ellipse((ex - 3, 120, ex + 1, 126), fill=(255, 255, 255))
    d.arc((104, 140, 152, 174), 20, 160, fill=(120, 40, 40), width=4)
    d.ellipse((78, 78, 104, 98), fill=(255, 246, 226))
    return glow(im, 6, .35)


def watercolor():
    base = Image.new("RGB", (S, S), (250, 246, 238))
    rnd = random.Random(11)
    cols = [(120, 190, 235), (240, 150, 190), (250, 205, 110), (150, 210, 170)]
    for i in range(7):
        layer = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(layer)
        cx, cy, r = rnd.randint(40, 216), rnd.randint(40, 216), rnd.randint(34, 70)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=140)
        layer = layer.filter(ImageFilter.GaussianBlur(10))
        edge = layer.filter(ImageFilter.FIND_EDGES).point(lambda v: min(255, v * 2))
        layer = ImageChops.add(layer, edge)
        base = Image.composite(Image.new("RGB", (S, S), cols[i % 4]), base, layer.point(lambda v: int(v * .75)))
    n = ImageOps.autocontrast(Image.effect_noise((S, S), 40).convert("L")).convert("RGB")
    return ImageChops.multiply(base, Image.blend(Image.new("RGB", (S, S), (255, 255, 255)), n, .14))


def neon():
    im = Image.new("RGB", (S, S), (8, 6, 22))
    lay = Image.new("RGB", (S, S), (0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.ellipse((58, 58, 198, 198), outline=(255, 40, 170), width=7)
    d.ellipse((88, 88, 168, 168), outline=(40, 220, 255), width=6)
    d.line((20, 214, 236, 214), fill=(40, 220, 255), width=5)
    d.line((36, 40, 100, 40), fill=(255, 40, 170), width=5)
    d.polygon([(128, 100), (150, 128), (128, 156), (106, 128)], outline=(190, 120, 255), width=5)
    im = ImageChops.screen(im, glow(lay, 10, 1.6))
    return ImageChops.screen(im, lay)


def minimal():
    im = Image.new("RGB", (S, S), (240, 238, 232))
    d = ImageDraw.Draw(im)
    d.ellipse((92, 80, 164, 152), fill=(214, 90, 60))
    d.line((60, 188, 196, 188), fill=(60, 58, 54), width=2)
    sh = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sh).ellipse((96, 160, 160, 170), fill=70)
    return Image.composite(Image.new("RGB", (S, S), (150, 144, 134)), im, sh.filter(ImageFilter.GaussianBlur(5)))


def sovietretro():
    im = vgrad((196, 176, 132), (226, 206, 160))
    d = ImageDraw.Draw(im)
    d.ellipse((176, 40, 214, 78), fill=(240, 226, 186))
    d.rectangle((0, 190, S, S), fill=(110, 96, 70))
    for bx, bw, bh in [(14, 92, 120), (122, 120, 96)]:
        top = 190 - bh
        d.rectangle((bx, top, bx + bw, 190), fill=(172, 152, 122), outline=(110, 94, 72), width=2)
        for wy in range(top + 12, 180, 24):
            for wx in range(bx + 10, bx + bw - 12, 22):
                d.rectangle((wx, wy, wx + 11, wy + 14), fill=(96, 98, 86) if (wx + wy) % 3 else (226, 200, 130))
    im = im.filter(ImageFilter.GaussianBlur(.9))
    im = Image.blend(im, Image.new("RGB", (S, S), (170, 150, 110)), .22)
    return grain(vignette(im, .6), .4)


def interior():
    im = Image.new("RGB", (S, S), (236, 228, 214))
    d = ImageDraw.Draw(im)
    d.polygon([(0, 0), (S, 0), (S, 150), (0, 150)], fill=(232, 224, 210))
    d.polygon([(0, 150), (S, 150), (S, S), (0, S)], fill=(168, 128, 92))
    for i in range(-6, 14):
        d.line((128 + (i - 4) * 10, 150, 128 + (i - 4) * 56, S), fill=(150, 112, 80), width=1)
    win = Image.new("RGB", (S, S), (0, 0, 0))
    ImageDraw.Draw(win).rectangle((150, 30, 230, 128), fill=(255, 250, 235))
    im = ImageChops.screen(im, win.filter(ImageFilter.GaussianBlur(12)))
    d = ImageDraw.Draw(im)
    d.rectangle((150, 30, 230, 128), fill=(250, 252, 255), outline=(120, 110, 100), width=3)
    d.line((190, 30, 190, 128), fill=(120, 110, 100), width=3)
    d.rounded_rectangle((26, 128, 138, 182), 12, fill=(96, 120, 140))
    d.rounded_rectangle((26, 104, 138, 142), 10, fill=(110, 136, 158))
    d.rounded_rectangle((152, 164, 224, 188), 6, fill=(120, 86, 60))
    d.ellipse((160, 130, 178, 164), fill=(86, 142, 96))
    return vignette(im, .25).filter(ImageFilter.GaussianBlur(.5))


def anim3d():
    im = rgrad((120, 226, 255), (170, 90, 220), .5, .3, 1.0)
    rnd = random.Random(2)
    bok = Image.new("RGB", (S, S), (0, 0, 0))
    d = ImageDraw.Draw(bok)
    for _ in range(14):
        x, y, r = rnd.randint(0, S), rnd.randint(0, S), rnd.randint(8, 22)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(90, 70, 110))
    im = ImageChops.screen(im, bok.filter(ImageFilter.GaussianBlur(4)))
    sh = Image.new("L", (S, S), 0)
    ImageDraw.Draw(sh).ellipse((70, 206, 186, 236), fill=120)
    im = Image.composite(Image.new("RGB", (S, S), (60, 30, 100)), im, sh.filter(ImageFilter.GaussianBlur(9)))
    d = ImageDraw.Draw(im)
    d.ellipse((92, 40, 112, 76), fill=(255, 120, 170))
    d.ellipse((144, 40, 164, 76), fill=(255, 120, 170))
    body = rgrad((255, 242, 170), (255, 150, 60), .4, .25, .8)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((64, 70, 192, 214), 62, fill=255)
    im = Image.composite(body, im, mask.filter(ImageFilter.GaussianBlur(.8)))
    d = ImageDraw.Draw(im)
    for ex in (104, 152):
        d.ellipse((ex - 17, 106, ex + 17, 148), fill=(255, 255, 255))
        d.ellipse((ex - 9, 116, ex + 9, 146), fill=(40, 30, 70))
        d.ellipse((ex - 4, 119, ex + 1, 126), fill=(255, 255, 255))
    d.chord((106, 152, 150, 190), 0, 180, fill=(150, 40, 70))
    return glow(im, 7, .3)


def cyberpunk():
    im = vgrad((22, 6, 52), (200, 40, 150))
    d = ImageDraw.Draw(im)
    rnd = random.Random(9)
    x = -4
    cols = [(255, 60, 190), (60, 230, 255), (255, 210, 80)]
    while x < S:
        w = rnd.randint(22, 44)
        h = rnd.randint(70, 190)
        d.rectangle((x, S - h, x + w, S), fill=(10, 8, 28), outline=(70, 40, 120), width=1)
        for wy in range(S - h + 8, S - 6, 11):
            for wx in range(x + 4, x + w - 5, 8):
                if rnd.random() < .45:
                    d.rectangle((wx, wy, wx + 3, wy + 5), fill=rnd.choice(cols))
        x += w + rnd.randint(0, 4)
    d.rectangle((70, 60, 118, 72), fill=(60, 230, 255))
    d.rectangle((150, 96, 200, 106), fill=(255, 60, 190))
    im = glow(im, 9, 1.0)
    rain = Image.new("RGB", (S, S), (0, 0, 0))
    rd = ImageDraw.Draw(rain)
    for _ in range(90):
        rx, ry = rnd.randint(0, S), rnd.randint(0, S)
        rd.line((rx, ry, rx - 4, ry + 16), fill=(150, 170, 255), width=1)
    return ImageChops.screen(im, rain.point(lambda v: int(v * .7)))


def film35():
    im = vgrad((234, 178, 112), (96, 70, 56))
    d = ImageDraw.Draw(im)
    d.ellipse((92, 70, 164, 142), fill=(255, 232, 170))
    im = glow(im, 14, 1.1)
    d = ImageDraw.Draw(im)
    ridge(d, 176, 26, (52, 38, 36), 4)
    ridge(d, 208, 16, (26, 20, 22), 8)
    red = Image.new("RGB", (S, S), (0, 0, 0))
    ImageDraw.Draw(red).ellipse((82, 60, 174, 152), outline=(255, 90, 40), width=5)
    im = ImageChops.screen(im, red.filter(ImageFilter.GaussianBlur(7)).point(lambda v: int(v * .7)))
    im = Image.blend(im, Image.new("RGB", (S, S), (200, 150, 100)), .1)
    im = grain(vignette(im, .5), .4)
    frame = Image.new("RGB", (S, S), (18, 14, 12))
    frame.paste(im.resize((S - 40, S - 20)), (20, 10))
    d = ImageDraw.Draw(frame)
    for y in range(8, S, 24):
        d.rounded_rectangle((5, y, 13, y + 12), 2, fill=(236, 226, 200))
        d.rounded_rectangle((S - 13, y, S - 5, y + 12), 2, fill=(236, 226, 200))
    return frame


def rmbg():
    """Local placeholder for the "Удалить фон" scenario: a checkerboard transparency backdrop (no network, no cost)."""
    im = Image.new("RGB", (S, S), (30, 30, 34))
    d = ImageDraw.Draw(im)
    cell = 16
    for y in range(0, S, cell):
        for x in range(0, S, cell):
            if (x // cell + y // cell) % 2:
                d.rectangle((x, y, x + cell, y + cell), fill=(46, 46, 52))
    d.ellipse((60, 50, 196, 206), fill=(210, 160, 110))
    return im


def mascot_cameo(mode):
    """A GPT Studio mascot cameo cropped from brand/dora_ref.webp — the flagship look for "anime" and "rmbg" ("Удалить фон"). Purely local
    (PIL only): no Kie call, no cost. Falls back to the procedural look of the same id if the reference image is missing."""
    if not os.path.isfile(DORA_REF):
        return (anime if mode == "anime" else rmbg)()
    im = ImageOps.fit(Image.open(DORA_REF).convert("RGB"), (S, S), Image.LANCZOS)
    if mode == "anime":
        im = ImageOps.posterize(im, 4)
        im = Image.blend(im, Image.new("RGB", (S, S), (255, 110, 170)), .12)
        return vignette(glow(im, 6, 1.05), .55)
    # rmbg: lift the subject onto the same transparency checkerboard used by rmbg(), no real matting (preview only)
    board = rmbg()
    return Image.composite(im, board, Image.new("L", (S, S), 235))


STYLES = {"photoreal": photoreal, "cinema": cinema, "anime": lambda: mascot_cameo("anime"), "render3d": render3d, "watercolor": watercolor,
          "neon": neon, "minimal": minimal, "sovietretro": sovietretro, "interior": interior, "anim3d": anim3d, "cyberpunk": cyberpunk,
          "film35": film35, "rmbg": lambda: mascot_cameo("rmbg")}


# ---------------------------------------------------------------- real samples through Kie.ai (one-time, paid)
KIE_BASE = "https://api.kie.ai"
KIE_MODEL = kie_client.KNOWN_IMAGE_ROUTES["seedream55"]   # seedream/5-5-text-to-image, 1.5K tier: $0.018/image (live /api/v1/models, 2026-12-18)
KIE_USD = 0.018
# Each non-mascot card gets its own scene (not one shared subject) so the strip reads as varied, high-trust samples: portraits, a product
# shot, architecture, 3D — the look applies through the same wording as the composer's style modifiers (app.html STYLES / SCEN_DESC).
KIE_SCENES = {
    "photoreal": ("a studio portrait of a woman in a tailored blazer, three-quarter view",
                  "photorealistic studio-quality photograph, natural skin and material textures, sharp focus, shallow depth of field"),
    "cinema": ("a detective standing in a rain-lit alley at night, coat collar up",
               "cinematic film still, deep color grading, anamorphic lens, dramatic rim light, widescreen composition"),
    "render3d": ("a small robot watering a potted plant on a wooden desk",
                 "Pixar-style 3D render, soft light, rounded shapes, smooth materials, warm palette"),
    "watercolor": ("a quiet harbor with fishing boats at sunrise",
                   "watercolor painting, soft gradients, transparent glazes, bleeding edges, paper texture, light pastel palette"),
    "neon": ("a street food vendor's cart on a rain-soaked city block at night",
             "neon cyberpunk night city, glowing signs, reflections on wet asphalt, pink and blue contrast"),
    "minimal": ("a single ceramic cup of coffee on an empty marble counter",
                "minimalist composition, lots of empty space, a single accent, calm limited palette, even soft light"),
    "sovietretro": ("a family having a picnic by a lake, an old car parked nearby",
                     "Soviet retro photo from the 1970s, film grain, faded warm tones, soft focus, light vignette"),
    "interior": ("a bright living room with a sofa, a bookshelf and large windows",
                 "architectural interior visualization rendering, soft daylight, realistic materials, wide-angle lens"),
    "anim3d": ("two friendly animated fox characters exploring a forest clearing",
               "3D animated feature film frame, expressive characters, volumetric light, bright colors, soft depth of field"),
    "cyberpunk": ("a lone courier on a motorcycle crossing a dense megacity overpass",
                  "cyberpunk megacity, neon lights, rain, holograms, dense fog, high contrast and cold shadows"),
    "anime": ("an expressive close-up anime portrait of a young woman with large bright eyes and windswept hair, centered, full head and shoulders in frame",
              "anime illustration, clean line art, vivid cel shading, detailed eyes, soft studio-like background"),
    "rmbg": ("a single sneaker as a crisp product cutout, centered, on a gray and white checkerboard transparency background",
             "clean product photo, sharp edges, even soft light, no shadow clutter, nothing cropped"),
    "film35": ("a street musician playing guitar on an old European square",
               "35mm film photograph, grain, vintage color grading, halation around highlights, muted blacks"),
}


def _kie_key():
    key = os.getenv("KIE_API_KEY", "").strip()
    env = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env")
    if not key and os.path.isfile(env):
        for line in open(env, encoding="utf-8"):
            if line.startswith("KIE_API_KEY="):
                key = line.split("=", 1)[1].strip().strip("\"'")
    return key


def _kie(method, path, key, body=None, opener=None):
    req = urllib.request.Request(KIE_BASE + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "gptstudio-style-previews"})
    with (opener or urllib.request.build_opener()).open(req, timeout=60) as resp:
        payload = json.load(resp)
    if payload.get("code") != 200:
        raise RuntimeError("Kie code %s" % payload.get("code"))   # never echo the response body: it may carry account details
    return payload["data"]


def kie_sample(name, key, opener):
    subject, look = KIE_SCENES[name]
    body = kie_client.image_payload(KIE_MODEL, "%s, %s" % (subject, look), ratio="1:1")
    task = _kie("POST", "/api/v1/jobs/createTask", key, {"model": KIE_MODEL, "input": body}, opener)["taskId"]
    for _ in range(90):
        time.sleep(4)
        info = _kie("GET", "/api/v1/jobs/recordInfo?taskId=" + task, key, opener=opener)
        if info.get("state") == "success":
            url = json.loads(info["resultJson"])["resultUrls"][0]
            with opener.open(urllib.request.Request(url, headers={"User-Agent": "gptstudio-style-previews"}), timeout=60) as resp:
                return Image.open(io.BytesIO(resp.read())).convert("RGB")
        if info.get("state") == "fail":
            raise RuntimeError("Kie task failed: %s" % str(info.get("failMsg"))[:120])
    raise RuntimeError("Kie task timed out")


def run_kie(names, confirmed, proxy):
    print("Kie.ai samples: %d x $%.3f = about $%.3f (model %s)%s" % (len(names), KIE_USD, KIE_USD * len(names), KIE_MODEL,
          "" if not skipped else " — skipping mascot id(s) " + ", ".join(sorted(skipped))))
    if not confirmed:
        print("Dry run: nothing was sent. Add --yes to spend it.")
        return 0
    key = _kie_key()
    if not key:
        print("KIE_API_KEY is not set (environment or .env).")
        return 1
    handlers = [urllib.request.ProxyHandler({"https": proxy, "http": proxy})] if proxy else []
    opener = urllib.request.build_opener(*handlers)
    failed = 0
    for name in names:
        try:
            ImageOps.fit(kie_sample(name, key, opener), (S, S), Image.LANCZOS).save(os.path.join(OUT, name + ".webp"), "WEBP", quality=82, method=6)
            print("wrote", name)
        except Exception as error:   # one failed style keeps its previous file; the run goes on
            failed += 1
            print("failed", name, type(error).__name__, str(error)[:120])
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--kie", action="store_true", help="real samples through Kie.ai (dry run unless --yes)")
    parser.add_argument("--yes", action="store_true", help="confirm the paid run")
    parser.add_argument("--only", default="", help="comma-separated style ids")
    parser.add_argument("--proxy", default=os.getenv("HTTPS_PROXY", ""), help="explicit proxy URL for the paid run")
    args = parser.parse_args()
    chosen = [n.strip() for n in args.only.split(",") if n.strip()] or list(STYLES)
    unknown = [n for n in chosen if n not in STYLES]
    if unknown:
        sys.exit("unknown style id: " + ", ".join(unknown))
    os.makedirs(OUT, exist_ok=True)
    if args.kie:
        sys.exit(run_kie(chosen, args.yes, args.proxy))
    random.seed(1)
    for name in chosen:
        STYLES[name]().convert("RGB").save(os.path.join(OUT, name + ".webp"), "WEBP", quality=82, method=6)
        print("wrote", name)
