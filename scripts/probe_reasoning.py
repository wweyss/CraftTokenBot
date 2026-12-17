"""Probe which chat model ids accept reasoning OFF (effort "none").

Usage:  python scripts/probe_reasoning.py [--save]
Needs OPENROUTER_API_KEY (and DATABASE_URL with --save). Reads the real `supported_parameters` from GET /api/v1/models, then for every
model that lists `reasoning` sends two max_tokens=1 requests (effort "none" and "low") through the project's explicit proxy. A model
whose "none" request is rejected with HTTP 400 while "low" succeeds gets reasoning_off_supported=false. The key is never printed.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aiohttp

import models_catalog as mc
import reasoning_caps
from ai_provider import proxy_url

URL = "https://openrouter.ai/api/v1"


async def ask(session, key, slug, effort):
    body = {"model": slug, "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}], "reasoning": {"effort": effort}}
    async with session.post(URL + "/chat/completions", json=body, proxy=proxy_url(), allow_redirects=False,
                            headers={"Authorization": f"Bearer {key}"}) as r:
        return r.status


async def main():
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60), trust_env=False) as session:
        async with session.get(URL + "/models", proxy=proxy_url(), allow_redirects=False) as r:
            support = reasoning_caps.parse_support(json.loads(await r.text()))
        rows = []
        for spec in mc.TEXT:
            slug = spec.model
            supported = support.get(slug)
            off = None
            if supported and key:
                none_status, low_status = await ask(session, key, slug, "none"), await ask(session, key, slug, "low")
                off = False if (none_status == 400 and low_status == 200) else True if none_status == 200 else None
            rows.append((slug, supported, off))
            print(f"{slug:44} reasoning={supported!s:5} off_supported={off}")
    if "--save" in sys.argv:
        from database import Database
        db = Database(os.environ["DATABASE_URL"])
        try:
            await db.save_reasoning_caps(rows)
        finally:
            await db.close()


if __name__ == "__main__":
    asyncio.run(main())
