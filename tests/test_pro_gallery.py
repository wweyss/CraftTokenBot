"""Static contract of the pro gallery pages (the browser behaviour is covered by tests/ui_pro_gallery_check.py)."""
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = open(os.path.join(ROOT, "app.html"), encoding="utf-8").read()
LANDING = open(os.path.join(ROOT, "landing.html"), encoding="utf-8").read()


def app_faq():
    return json.loads(re.search(r"const FAQ_ITEMS=(\[.*?\]);\n", APP, re.S).group(1))


class ProGalleryTests(unittest.TestCase):
    def test_sidebar_has_faq_instead_of_topup(self):
        self.assertIn("const BOTTOM=[['faq','support','Вопросы и ответы']];", APP)
        self.assertNotIn("['wallet','wallet','Пополнить']", APP)

    def test_faq_has_eight_answers_in_sync_with_the_landing(self):
        items = app_faq()
        self.assertEqual(len(items), 8)
        landing = re.findall(r'<details class="fq"><summary>(.*?)</summary><div class="fqb"><div><p>(.*?)</p></div></div></details>', LANDING)
        self.assertEqual([q for q, _ in items], [q for q, _ in landing])
        text = " ".join(a for _, a in items)
        for needle in ("ст. 32", "support@gptstudioai.ru", "info@gptstudioai.ru", "срока сгорания", "Размышлениями", "коммерческих"):
            self.assertIn(needle, text + " ".join(q for q, _ in items))

    def test_gallery_css_follows_the_spec(self):
        for css in ("padding-bottom:160px", "column-gap:10px", "border-radius:16px",
                    "position:fixed;left:var(--side);right:0;bottom:0;height:145px;pointer-events:none;z-index:40",
                    "rgba(10,11,16,0) 0%,rgba(10,11,16,.72) 65%,rgba(10,11,16,.96) 100%",
                    "background:rgba(18,20,28,.68)", "blur(28px) saturate(170%)", "border:1px solid rgba(255,255,255,.12)", "0 20px 50px rgba(0,0,0,.55)", "border-radius:22px",
                    ".ccb{width:34px;height:34px"):
            self.assertIn(css, APP)

    def test_landing_showcase_is_twice_as_large(self):
        self.assertIn(".slice(0,200).map(", LANDING)
        self.assertIn("seen.has(k)", LANDING)
        self.assertIn("SITE_TRENDS_PUBLIC_CAP = 200", open(os.path.join(ROOT, "web_platform.py"), encoding="utf-8").read())
        self.assertNotIn("mousemove", LANDING.split("const FLOW_ORDER")[1].split("levitating backdrop")[0])  # the mosaic never tracks the mouse globally (only Before/After cards follow the pointer inside themselves)
        self.assertNotIn("Повторить", LANDING.split('<section id="trends">')[1].split("</section>")[0])  # no repeat button on the mosaic (it lives in the viewer)

    def test_clean_start_curtain_and_library_cloud(self):
        self.assertNotIn("Все тренды →", APP)
        self.assertIn("padding-top:12px", APP)
        self.assertIn("function trendCompare(", APP)
        self.assertIn("requestAnimationFrame(paint)", APP)
        self.assertIn("trendCard(t,i,openTrend,true)", APP)
        self.assertIn("box-shadow:0 10px 24px rgba(0,0,0,.6)", APP)  # mahjong cloud
        self.assertIn(".lempty.dive .lcloud{transform:scale(1.65);opacity:0}", APP)
        self.assertIn("rgba(14,16,22,.42)", APP)

    def test_trend_cards_are_not_selectable_or_draggable(self):
        for src, sel in ((APP, ".tmc,.tmc *{-webkit-user-select:none;user-select:none"), (LANDING, ".tc,.tc *,.ba,.ba *{-webkit-user-select:none;user-select:none")):
            self.assertIn(sel, src)
            self.assertIn("draggable", src)
        self.assertIn("draggable:false", APP)
        self.assertIn("setAttribute('draggable','false')", LANDING)
        self.assertIn("Подхватить идею из Трендов →", APP)

    def test_complaints_do_not_go_to_telegram(self):
        src = open(os.path.join(ROOT, "web_platform.py"), encoding="utf-8").read()
        self.assertIn("add_error_report", src)
        self.assertNotIn("Жалоба на ошибку генерации", src)
        self.assertIn("⚑ Жалобы на ошибки", open(os.path.join(ROOT, "admin_panel.js"), encoding="utf-8").read())
        self.assertNotIn("⚑ Жалобы на ошибки", APP)  # the whole panel lives in the server-side bundle


if __name__ == "__main__":
    unittest.main()
