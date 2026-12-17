"""One-off: renders a short Russian sample of each preset voice into static/voices/<voice id>.mp3 (one file per voice of models_catalog.VOICES, 16 voices, ~$0.10 in total).

    FAL_KEY=... python scripts/generate_voice_previews.py [--force]

Run it once on a trusted machine and commit the mp3 files; the studio then plays them as static files, so a click on ▶ never
reaches the paid API. Existing files are kept unless --force is given. The ids come from models_catalog.VOICES.
"""
import asyncio
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

import fal_client  # noqa: E402
import models_catalog as mc  # noqa: E402

TEXT = "Здравствуйте! Так звучит мой голос в GPT Studio."
OUT = os.path.join(ROOT, "static", "voices")


async def main(force: bool) -> int:
    if not fal_client.enabled():
        print("FAL_KEY is not set")
        return 1
    os.makedirs(OUT, exist_ok=True)
    for key in mc.VOICE_KEYS:
        path = os.path.join(OUT, key + ".mp3")
        if os.path.isfile(path) and not force:
            print("skip", key)
            continue
        endpoint, body = fal_client.tts_request(TEXT, key)
        data, _ = await fal_client.run(endpoint, body, "audio", "образец голоса")
        with open(path, "wb") as f:
            f.write(data)
        print("saved", key, len(data), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main("--force" in sys.argv)))
