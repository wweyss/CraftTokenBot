"""Generate the preview pictures of batch 2 through the project's own pipeline (real, PAID calls).
Needs FAL_KEY (FLUX 3.1) and OPENROUTER_API_KEY (Nano Banana) in the environment / .env; HTTPS_PROXY as in production.
Idempotent: files that already exist in scripts/trends_batch2_assets/ are skipped. Cards that need a photo are rendered from
a neutral generated reference (a plain studio portrait / object created first by the same pipeline), never from a real person.
    python scripts/generate_trends_batch2_assets.py [--only 101,102] [--max-usd 3]"""
import argparse
import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
ASSETS = os.path.join(HERE, "trends_batch2_assets")


def load_env():
    path = os.path.join(ROOT, ".env")
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def render(spec, prompt, ratio, refs=None):
    import fal_client
    from ai_provider import AIConfig, generate_image
    if fal_client.is_image_endpoint(spec.model):
        return await fal_client.generate_image(spec.model, prompt, ratio, refs)
    cfg = AIConfig.from_env()
    return await generate_image(cfg, spec.model, prompt, ratio, refs)


async def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--max-usd", type=float, default=3.0, help="stop after this much estimated provider cost")
    args = ap.parse_args()
    import models_catalog as mc
    from trends_batch2 import T
    if not (os.getenv("OPENROUTER_API_KEY") or os.getenv("FAL_KEY")):
        sys.exit("Нет ключей: задайте OPENROUTER_API_KEY и/или FAL_KEY (в .env или окружении).")
    os.makedirs(ASSETS, exist_ok=True)
    only = {int(x) for x in args.only.split(",") if x.strip()}
    spent, failed = 0.0, []
    for num, slug, title, cat, badge, key, refs, ratio, desc, prompt in T:
        out = os.path.join(ASSETS, f"{num}_{slug}.png")
        if (only and num not in only) or os.path.isfile(out):
            continue
        spec = mc.ALL[key]
        if spent >= args.max_usd:
            print("лимит расходов достигнут, остановка")
            break
        try:
            # a card that needs the user's photo is previewed from a neutral prompt without a person's photo
            text = prompt.replace("the person from the photo", "a young adult").replace("the person in the photo", "a young adult") \
                .replace("from the photo", "").replace("in the photo", "")
            result = await render(spec, text, ratio)
            with open(out, "wb") as handle:
                handle.write(result.data if isinstance(result.data, (bytes, bytearray)) else result.data.read())
            spent += float(getattr(result, "api_usd", None) or spec.fallback_usd)
            print("ok", num, slug)
        except Exception as error:  # one failure never stops the batch
            failed.append((num, str(error)[:120]))
            print("FAIL", num, slug, type(error).__name__)
    print(f"готово, оценка расходов ≈ ${spent:.2f}; ошибок: {len(failed)}")


if __name__ == "__main__":
    asyncio.run(main())
