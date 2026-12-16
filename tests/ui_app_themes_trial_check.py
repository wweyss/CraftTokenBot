"""Headless-browser check (not part of `unittest discover`) at 1920x1080, 1366x768 and 390x844 for app.html:
three themes (+ ?theme=, gs_theme, analytics events), the compact slide-out sidebar and the «Вопросы и ответы» label,
the seamless empty-Library cloud + glass control plate, the Music tab (modes, models, lyrics caps, no duration, player + cover),
the free trial hint and the «Скачать без водяного знака» button, the referral link, the Telegram bonus badge and card,
no horizontal scroll and no console errors.

    python tests/ui_app_themes_trial_check.py [--channel msedge] [--shots DIR]

Serves app.html with a mocked API (no network, no paid calls)."""
import argparse
import http.server
import json
import os
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8cfc0f01f0005000201a5f645400000000049454e44ae426082")
SKIP_TOUR = "try{localStorage.setItem('gptstudio_onboarding_done','1')}catch(e){}"
STATE = {}
EVENTS = []
GENERATE = []


def reset(**kw):
    STATE.clear()
    STATE.update(dict(linked=False, trial=False, history="empty", balance=500, auto_split=False, bonus_tg=50), **kw)
    EVENTS.clear()
    GENERATE.clear()


def catalog():
    def it(key, kind, name, price=5, **kw):
        d = {"key": key, "kind": kind, "name": name, "desc": name + " — описание", "glyph": "✦", "price": price, "paid_only": False, "bonus_ok": True,
             "brand": key, "hint": "", "recommended": False, "is_new": False, "ref": kind == "image"}
        d.update(kw)
        return d
    items = [it("primary", "text", "GPT Text", 2), it("flux", "image", "FLUX", 4, maxprompt=2000), it("banana3", "image", "Nano Banana 3", 9, maxprompt=2000),
             it("suno", "music", "Suno", 12, ref=False), it("minimax_music", "music", "MiniMax Music", 8, ref=False),
             it("voice_tts", "voice", "Диктор", 3, ref=False, max_chars=2000, voices=[{"id": "v1", "name": "Анна", "hint": ""}]),
             it("wan", "video", "Wan", 20, ref=True), it("edit_speed", "edit", "Скорость", 5), it("edit_quality", "edit", "Качество", 9)]
    return {"ok": True, "items": items, "edit_presets": []}


def me():
    if STATE.get("guest"):
        return {"ok": True, "user": None, "csrf": "x", "links": {}, "bonus": {}}
    user = {"id": "1", "name": "Тест", "paid": STATE["balance"], "bonus": 0, "telegram_linked": STATE["linked"], "history_retention": "30d",
            "web_label": "#WEB-4", "ref_link": "https://gptstudioai.ru/?ref=WEB-4", "providers": ["email"]}
    if STATE["trial"]:
        user["trial"] = {"available": True, "model": "flux", "model_name": "FLUX"}
    return {"ok": True, "csrf": "x", "enhance_prices": {}, "user": user,
            "links": {"bot": "https://t.me/CraftToken_bot", "miniapp": "https://t.me/CraftToken_bot/app", "ref": "https://gptstudioai.ru/?ref="},
            "bonus": {"tg_link": STATE["bonus_tg"]}}


def history():
    h = STATE["history"]
    base = {"status": "succeeded", "action": "generate", "created_at": "2026-12-01T10:00:00+00:00"}
    if h == "music":
        return [dict(base, id="m1", model="suno", prompt="Лирическая песня про осень", files=[{"index": 0, "mime": "audio/mpeg", "name": "a.mp3"}, {"index": 1, "mime": "image/png", "name": "c.png"}]),
                dict(base, id="m2", model="minimax_music", prompt="Спокойный lo-fi", files=[{"index": 0, "mime": "audio/mpeg", "name": "b.mp3"}])]
    if h == "wm":
        return [dict(base, id="w1", model="flux", prompt="Кот в шляпе", watermarked=True, files=[{"index": 0, "mime": "image/png", "name": "x.png"}])]
    return []


class Handler(http.server.BaseHTTPRequestHandler):
    def send(self, status, body, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

    def do_GET(self):
        path = self.path.split("#")[0]
        bare = path.split("?")[0]
        if bare in ("/", "/app", "/app.html"):
            return self.send(200, open(os.path.join(ROOT, "app.html"), "rb").read(), "text/html; charset=utf-8")
        if "/media" in path:
            return self.send(200, PNG, "image/png")
        if bare.startswith("/api/miniapp/history/") and "/download" in bare:
            return self.send(200, PNG if "i=1" in path or "w1" in path else b"ID3", "image/png" if "i=1" in path or "w1" in path else "audio/mpeg")
        if bare == "/api/auth/me":
            return self.send(200, me())
        if bare == "/api/public/theme-config":
            return self.send(200, {"ok": True, "auto_split": STATE["auto_split"]})
        if bare.startswith("/api/miniapp/catalog"):
            return self.send(200, catalog())
        if bare.startswith("/api/auth/methods"):
            return self.send(200, {"ok": True, "methods": {"email": True, "telegram": True, "yandex": False, "google": False}})
        if bare.startswith("/api/web/topup"):
            return self.send(200, {"ok": True, "bot": "CraftToken_bot", "channel": "", "methods": {"stars": True}, "packages": []})
        if bare.startswith("/api/miniapp/history"):
            return self.send(200, {"ok": True, "items": history(), "next": None})
        if bare.startswith("/api/public/site-trends"):
            items = [{"id": i, "title": "t", "kind": "image", "mode": "image", "model": "flux", "prompt": "p", "media_url": f"/api/public/site-trends/{i}/media"} for i in range(1, 9)]
            return self.send(200, {"ok": True, "items": items})
        if bare.startswith("/api/profile/overview"):
            return self.send(200, {"ok": True, "id": "x", "ref_link": "https://t.me/CraftToken_bot?start=ref_1", "sessions": [], "stats": {}})
        return self.send(200, {"ok": True, "items": []})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/api/web/theme-event"):
            EVENTS.append(json.loads(body or b"{}"))
            return self.send(200, {"ok": True})
        if self.path.startswith("/api/miniapp/generate"):
            GENERATE.append(body.decode("utf-8", "replace"))
            return self.send(202, {"ok": True, "generation_id": "g1"})
        return self.send(200, {"ok": True})

    def log_message(self, *a):
        pass


def run(args):
    from playwright.sync_api import sync_playwright
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    shots = args.shots or os.path.join(tempfile.gettempdir(), "gs_themes_shots")
    os.makedirs(shots, exist_ok=True)
    failures = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel or None)
        for w, h in ((1920, 1080), (1366, 768), (390, 844)):
            tag = f"{w}x{h}"
            desktop = w > 900
            ctx = browser.new_context(viewport={"width": w, "height": h})
            ctx.add_init_script(SKIP_TOUR)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)

            def fail(msg):
                failures.append(f"{tag}: {msg}")

            def goto(url):
                page.goto('about:blank')
                page.goto(url)

            def snap(name):
                page.screenshot(path=os.path.join(shots, f"{tag}-{name}.png"))

            def noscroll(where):
                if page.evaluate("() => document.documentElement.scrollWidth > innerWidth + 1"):
                    fail(f"horizontal scroll on {where}")

            # ---- themes + analytics + sidebar + referral + Telegram bonus (unlinked account, trial off)
            reset()
            goto(base + "/app#profile")
            page.wait_for_selector(".thsw button", timeout=8000)
            if page.evaluate("() => document.documentElement.getAttribute('data-theme')") != "default":
                fail("default theme attribute")
            names = page.locator(".thsw button").all_inner_texts()
            if names != ["Классика", "Индиго-минимализм", "Warm Luxury"]:
                fail(f"theme switcher labels {names}")
            vid = page.evaluate("() => localStorage.getItem('gs_vid')")
            if not vid or len(vid) < 12:
                fail(f"visitor id {vid}")
            page.wait_for_timeout(300)
            if not any(e.get("event") == "view" for e in EVENTS) or not any(e.get("event") == "active" for e in EVENTS):
                fail(f"theme events {EVENTS}")
            for e in EVENTS:
                if len(json.dumps(e)) > 512 or set(e) != {"visitor_id", "theme", "event"}:
                    fail(f"bad event payload {e}")
            bgs = {}
            for t, label in (("indigo", "Индиго-минимализм"), ("luxury", "Warm Luxury"), ("default", "Классика")):
                page.click(f".thsw button:has-text('{label}')")
                page.wait_for_timeout(150)
                if page.evaluate("() => document.documentElement.getAttribute('data-theme')") != t or page.evaluate("() => localStorage.getItem('gs_theme')") != t:
                    fail(f"switch to {t}")
                bgs[t] = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
                snap(f"profile-{t}")
            if bgs["luxury"] != "rgb(11, 10, 9)" or bgs["indigo"] == bgs["default"]:
                fail(f"theme backgrounds {bgs}")
            if not any(e.get("event") == "switch" and e.get("theme") == "luxury" for e in EVENTS):
                fail("no switch event")
            noscroll("profile")
            # referral + Telegram card + badge in the profile
            ref = page.locator(".refcard input").input_value()
            if ref != "https://gptstudioai.ru/?ref=WEB-4":
                fail(f"ref link {ref}")
            if "впервые пополнит" not in page.locator(".refcard").inner_text():
                fail("referral explanation")
            card = page.locator(".tgcard").first
            if card.get_attribute("href") != "https://t.me/CraftToken_bot/app" or card.get_attribute("target") != "_blank" or "noopener" not in (card.get_attribute("rel") or ""):
                fail("Telegram card link")
            if "+50" not in page.locator(".lrow .tgb").first.inner_text():
                fail("Telegram badge on the profile")
            page.click("#pchip")
            page.wait_for_selector("#ppop:not([hidden])")
            if not page.locator("#ppop .pm-linkrow .tgb").count() or not page.locator("#ppop .tgcard").count():
                fail("badge/card missing in the profile menu")
            page.wait_for_timeout(500)
            snap("profile-menu")
            page.keyboard.press("Escape")
            # linked account: no badge anywhere
            STATE["linked"] = True
            goto(base + "/app#profile")
            page.wait_for_selector(".thsw button")
            page.click("#pchip")
            if page.locator(".tgb").count():
                fail("Telegram badge must be hidden after linking")
            page.keyboard.press("Escape")
            STATE["linked"] = False
            # ?theme= and auto split
            goto(base + "/app?theme=indigo#profile")
            page.wait_for_selector(".thsw button")
            if page.evaluate("() => document.documentElement.getAttribute('data-theme')") != "indigo":
                fail("?theme=indigo")
            ctx2 = browser.new_context(viewport={"width": w, "height": h})
            ctx2.add_init_script(SKIP_TOUR)
            p2 = ctx2.new_page()
            STATE["auto_split"] = True
            p2.goto(base + "/app#profile")
            p2.wait_for_selector(".thsw button")
            p2.wait_for_timeout(400)
            if p2.evaluate("() => localStorage.getItem('gs_theme')") not in ("default", "indigo", "luxury"):
                fail("auto_split did not store a theme")
            ctx2.close()
            STATE["auto_split"] = False

            # ---- sidebar
            goto(base + "/app#images")
            page.wait_for_selector(".ustage")
            side = page.evaluate("() => { const a=document.getElementById('side'); return {w:a.getBoundingClientRect().width, t:a.innerText, l:[...a.querySelectorAll('.lb')].map(x=>x.textContent)} }")
            if "❓" in side["t"] or "FAQ" in side["t"] or "Вопросы и ответы" not in side["l"]:
                fail(f"FAQ label {side['l']}")
            if desktop:
                if abs(side["w"] - 64) > 2:
                    fail(f"resting sidebar width {side['w']}")
                if page.evaluate("() => getComputedStyle(document.querySelector('#side .lb')).opacity") != "0":
                    fail("labels visible at rest")
                m0 = page.evaluate("() => document.querySelector('main').getBoundingClientRect().left")
                snap("sidebar-rest")
                page.hover("#side a[data-k=library]")
                page.wait_for_timeout(450)
                w2 = page.evaluate("() => document.getElementById('side').getBoundingClientRect().width")
                m1 = page.evaluate("() => document.querySelector('main').getBoundingClientRect().left")
                if w2 < 240 or m0 != m1:
                    fail(f"hover width {w2}, main {m0}->{m1}")
                if page.evaluate("() => getComputedStyle(document.querySelector('#side .lb')).opacity") != "1":
                    fail("labels hidden on hover")
                snap("sidebar-hover")
                page.mouse.move(w - 5, h - 5)
            else:
                if page.evaluate("() => document.getElementById('side').getBoundingClientRect().right") > 5:
                    fail("mobile drawer must stay off-screen")
                page.click("#side-toggle")
                page.wait_for_timeout(350)
                snap("mobile-drawer")
                page.click("#backdrop", position={"x": w - 10, "y": 300})
            noscroll("studio")

            # ---- empty library: seamless cloud + glass plate
            reset()
            goto(base + "/app#library")
            page.wait_for_selector(".lempty .lcc", timeout=8000)
            page.wait_for_timeout(900)
            page.add_style_tag(content='.lcloud,.lcloud .lcc{pointer-events:auto!important}.lempty-card{pointer-events:none!important}')
            gaps = page.evaluate("""() => { const r=document.querySelector('.lempty').getBoundingClientRect(); let bad=0,n=0;
              for(let x=r.left+4;x<r.right;x+=Math.max(12,r.width/40)) for(let y=r.top+4;y<r.bottom;y+=Math.max(12,r.height/24)){
                n++; if(![...document.elementsFromPoint(x,y)].some(e=>e.classList&&e.classList.contains('lcc'))) bad++ } return [bad,n,document.querySelectorAll('.lcc').length] }""")
            if gaps[0]:
                fail(f"cloud has {gaps[0]}/{gaps[1]} uncovered sample points ({gaps[2]} cards)")
            glass = page.evaluate("() => { const g=document.querySelector('.lglass'); const s=getComputedStyle(g); return [s.position,s.backdropFilter||s.webkitBackdropFilter, g.innerText.includes('Корзина'), g.innerText.includes('Старые'), g.getBoundingClientRect().top] }")
            if glass[0] != "sticky" or "blur" not in glass[1] or not glass[2] or not glass[3]:
                fail(f"glass plate {glass}")
            snap("library-empty")
            noscroll("library")

            # ---- music: player in the library
            STATE["history"] = "music"
            goto(base + "/app#library")
            page.wait_for_selector(".aplr", timeout=8000)
            if page.locator(".aplr").count() != 2 or page.locator(".aplr .ap-cover img").count() != 1:
                fail("library players / cover image count")
            for sel in (".ap-play", ".ap-seek", ".ap-mute", ".ap-dl"):
                if not page.locator(f".aplr {sel}").count():
                    fail(f"player lacks {sel}")
            page.wait_for_timeout(600)
            snap("library-music")
            page.locator(".lcell").first.click(position={"x": 10, "y": 10})
            page.wait_for_selector("dialog.lbox .aplr", timeout=4000)
            if page.locator("dialog.lbox .ap-vol").count() != 1:
                fail("lightbox player volume")
            snap("lightbox-music")
            page.keyboard.press("Escape")

            # ---- music tab
            reset()
            goto(base + "/app#music")
            page.wait_for_selector(".mus", timeout=8000)
            if page.locator(".ucomp-bar .pdur, .ucomp-bar [title='Длительность']").count():
                fail("music keeps a duration pill")
            modes = page.locator(".mseg-b").all_inner_texts()
            if modes != ["По описанию (Авто-текст)", "Свой текст песни (Custom Lyrics)"]:
                fail(f"music modes {modes}")
            if not page.locator(".ulyr").is_hidden():
                fail("lyrics visible in auto mode")
            tags = page.locator(".mtag").all_inner_texts()
            if "Lo-fi" not in tags or "Инструментал" not in tags:
                fail(f"music tags {tags}")
            snap("music-auto")
            page.click(".mseg-b:has-text('Свой текст')")
            if page.locator(".ulyr").is_hidden() or page.locator(".ulyrics").get_attribute("maxlength") != "3000":
                fail("suno lyrics cap")
            page.fill(".ulyrics", "Куплет раз\nПрипев два")
            page.click(".mtag:has-text('Поп')")
            page.click("#st-model")
            page.click("[role=option]:has-text('MiniMax'), .mppanel :text('MiniMax')")
            page.wait_for_timeout(200)
            if page.locator(".ulyrics").get_attribute("maxlength") != "600" or "600" not in page.locator(".mcnt").inner_text():
                fail("minimax lyrics cap")
            snap("music-lyrics-minimax")
            page.fill("#st-prompt", "Грустная баллада")
            page.press("#st-prompt", "Enter")
            page.wait_for_timeout(500)
            if not GENERATE:
                fail("music generate not sent")
            else:
                body = GENERATE[0]
                if 'name="duration"' in body or "Поп" not in body or 'name="lyrics"' not in body or "minimax_music" not in body:
                    fail("music request body " + body[:300].replace("\r\n", "|"))
            noscroll("music")

            # ---- trial + watermark
            reset(trial=True, balance=0)
            goto(base + "/app#images")
            page.wait_for_selector(".trialhint", timeout=8000)
            txt = page.locator(".trialhint").inner_text()
            if "1 бесплатная пробная генерация" not in txt or "FLUX" not in txt or "водяным знаком" not in txt:
                fail(f"trial hint {txt}")
            if "пробная" not in page.locator("#st-price").inner_text():
                fail("trial price label")
            snap("trial")
            noscroll("trial")
            reset(trial=True, balance=0, history="wm")
            goto(base + "/app#library")
            page.wait_for_selector(".lcell .lwm", timeout=8000)
            snap("library-watermark")
            page.locator(".lcell").first.click(position={"x": 20, "y": 20})
            page.wait_for_selector("dialog.lbox .wmbtn", timeout=4000)
            page.click("dialog.lbox .wmbtn")
            page.wait_for_timeout(500)
            if "wallet" not in page.evaluate("() => location.hash") and not page.locator(".topupdlg[open]").count():
                fail("watermark button did not open the wallet")

            if errors:
                fail(f"console errors: {errors[:4]}")
            ctx.close()
        browser.close()
    print(f"screenshots: {shots}")
    if failures:
        print("FAILED")
        for f in failures:
            print(" -", f)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", default="msedge")
    ap.add_argument("--shots", default="")
    raise SystemExit(run(ap.parse_args()))
