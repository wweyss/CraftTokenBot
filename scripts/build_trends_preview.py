"""Builds trends_preview.html (+ trends_preview.png with --shot) from trends_batch2.py and scripts/trends_batch2_assets/.
A card without a generated picture is shown as a labelled placeholder, never as a fake result."""
import html
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from trends_batch2 import T  # noqa: E402

GR = ["#be123c,#f97316", "#4f46e5,#06b6d4", "#0f766e,#84cc16", "#7c3aed,#ec4899", "#b45309,#fcd34d", "#1d4ed8,#a78bfa"]
cards, have = [], 0
for i, (num, slug, title, cat, badge, key, refs, ratio, desc, prompt) in enumerate(T):
    f = os.path.join("scripts", "trends_batch2_assets", f"{num}_{slug}.png")
    ok = os.path.isfile(os.path.join(ROOT, f))
    have += ok
    media = f'<img src="{f.replace(os.sep, "/")}" alt="">' if ok else '<div class="ph">превью не сгенерировано<br><small>нужны FAL_KEY / OPENROUTER_API_KEY</small></div>'
    cards.append(f'<article class="c" style="--g:linear-gradient(160deg,{GR[i % len(GR)]})"><div class="m">{media}<span class="b">{html.escape(badge)}</span>'
                 f'<span class="n">{num}</span></div><h3>{html.escape(title)}</h3><p>{html.escape(desc)}</p><small>{html.escape(cat)} · {key}{" · фото-референс" if refs else ""}</small></article>')
page = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>GPT Studio — 30 новых трендов</title><style>
*{{box-sizing:border-box}}body{{margin:0;padding:20px 24px;background:#0b0d10;color:#eee;font:13px/1.35 Montserrat,Roboto,system-ui,sans-serif}}
h1{{font-size:18px;margin:0 0 2px}}.s{{color:#8e8a84;margin:0 0 14px;font-size:12px}}
.g{{display:grid;grid-template-columns:repeat(6,1fr);gap:12px}}.c{{min-width:0}}
.m{{position:relative;aspect-ratio:3/4;border-radius:14px;overflow:hidden;background:var(--g)}}.m img{{width:100%;height:100%;object-fit:cover;display:block}}
.ph{{position:absolute;inset:0;display:grid;place-content:center;text-align:center;font-size:11px;padding:8px;color:#fff;text-shadow:0 1px 8px rgba(0,0,0,.5)}}
.b{{position:absolute;left:6px;bottom:6px;background:rgba(0,0,0,.6);padding:2px 7px;border-radius:99px;font-size:9.5px}}.n{{position:absolute;right:6px;top:6px;font-size:10px;opacity:.8}}
h3{{font-size:12px;margin:7px 0 2px}}p{{margin:0 0 3px;font-size:10.5px;color:#a9a59e}}small{{color:#77736d;font-size:9.5px}}
</style></head><body><h1>30 новых трендов (пакет 2) — предпросмотр</h1>
<p class="s">Готовых картинок: {have} из 30. Карточки без картинки — заглушки; реальные превью создаёт scripts/generate_trends_batch2_assets.py (платные вызовы, нужны ключи).</p>
<div class="g">{''.join(cards)}</div></body></html>"""
open(os.path.join(ROOT, "trends_preview.html"), "w", encoding="utf-8").write(page)
if "--shot" in sys.argv:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        pg = b.new_page(viewport={"width": 1440, "height": 1200}, device_scale_factor=1.5)
        pg.goto("file:///" + os.path.join(ROOT, "trends_preview.html").replace("\\", "/"))
        pg.wait_for_timeout(400)
        pg.screenshot(path=os.path.join(ROOT, "trends_preview.png"), full_page=False)
        b.close()
print("preview built, pictures:", have)
