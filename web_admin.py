"""Administrator-only and unified-Trends handlers of the web platform (mixed into WebPlatform).

Zero exposure: every /api/admin/* route answers a plain 404 to anybody who is not a confirmed administrator, and the whole panel
(markup, styles, scripts) lives in admin_panel.js, served only by /api/admin/panel-bundle after the server-side check."""
import datetime as dt
import logging
import os
import re
from decimal import Decimal

from aiohttp import web

import models_catalog as mc
import openrouter_pricing
import pricing
import provider_prices
from cbr_rate import get_usd_rub

PANEL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin_panel.js")
MSK = dt.timezone(dt.timedelta(hours=3))
log = logging.getLogger(__name__)
VIRTUAL_BASE = 5000000000000000

# prompt keywords -> trend category (first match wins; the admin-set category of an official card always wins)
CATEGORY_KEYWORDS = (
    ("Портреты", ("портрет", "portrait", "селфи", "selfie", "лицо", "face", "headshot")),
    ("Аниме и арт", ("аниме", "anime", "манга", "manga", "иллюстрац", "illustration", "арт", "painting", "живопис", "cartoon", "мульт")),
    ("Видео-эффекты", ("видео", "video", "анимац", "animation", "движен", "motion", "кинемат", "cinematic")),
    ("Продукты и реклама", ("продукт", "product", "реклам", "advert", "упаков", "packaging", "логотип", "logo", "баннер", "banner")),
    ("Природа и пейзаж", ("пейзаж", "landscape", "природ", "nature", "горы", "mountain", "море", "ocean", "лес", "forest", "закат", "sunset")),
    ("Город и интерьер", ("город", "city", "улиц", "street", "интерьер", "interior", "архитектур", "architecture", "здание")),
    ("Фэнтези и сай-фай", ("фэнтези", "fantasy", "дракон", "dragon", "космос", "space", "робот", "robot", "киберпанк", "cyberpunk", "sci-fi")),
    ("Еда", ("еда", "food", "блюдо", "dish", "десерт", "dessert", "кофе", "coffee")),
)


def classify(prompt, fallback="Разное"):
    text = (prompt or "").lower()
    for name, words in CATEGORY_KEYWORDS:
        if any(w in text for w in words):
            return name
    return fallback


def web_label(uid):
    """#WEB-N for a virtual browser account, 'TG <id>' for a Telegram id."""
    uid = int(uid)
    return f"#WEB-{uid - VIRTUAL_BASE}" if uid >= VIRTUAL_BASE else f"TG {uid}"


def parse_account(text):
    """'#WEB-4' / 'WEB-4' / '5000000000000004' / a Telegram id -> int user id, else None."""
    text = str(text or "").strip()
    m = re.fullmatch(r"#?WEB-(\d{1,15})", text, re.I)
    if m:
        return VIRTUAL_BASE + int(m.group(1))
    return int(text) if text.isdigit() and len(text) <= 18 else None


def not_found():
    return web.json_response({"ok": False, "error": "Not Found"}, status=404, headers={"Cache-Control": "no-store"})


class AdminMixin:
    PROVIDER_BUDGET_KEYS = ("daily_provider_budget_usd",)

    # ----------------------------------------------------------------- panel bundle (Zero-Exposure)
    async def admin_panel_bundle(self, request):
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        try:
            with open(PANEL_FILE, "rb") as f:
                body = f.read()
        except OSError:
            return not_found()
        return web.Response(body=body, content_type="application/javascript", charset="utf-8",
                            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    async def admin_not_found(self, request):
        """Any other /api/admin/* path: 404 for everybody (an administrator gets the same, so nothing leaks through probing)."""
        return not_found()

    # ----------------------------------------------------------------- unified Trends feed (official cards + approved user works)
    async def trends_feed(self, request):
        sort = "new" if request.query.get("sort") == "new" else "popular"
        try:
            site = [r for r in await self.db.list_site_trends("trend", enabled_only=True)]
        except Exception:
            site = []
        try:
            users = [r for r in await self.db.list_user_publications(200) if self.work_file(r)[0]]
        except Exception:
            users = []
        viewer, _ = await self.session(request)
        try:
            liked = await self.db.liked_site_trend_ids(viewer) if viewer is not None else set()
        except Exception:
            liked = set()
        items = []
        for r in site:
            it = self.site_item(r)
            it["liked"] = int(r["id"]) in liked
            it.update(source="official", created_at=r["created_at"].isoformat(), stars=it.get("stars", 0), author="")
            it["category"] = it.get("category") or classify(it.get("prompt"))
            items.append(it)
        for r in users:
            it = self.trend_public(r)
            it.update(source="user", id="u:" + it["id"], gid=it["id"], created_at=r["created_at"].isoformat(), stars=0,
                      category=classify(r["prompt"]), description="", badge="", official=False, mine=viewer is not None and int(r["user_id"]) == int(viewer))
            items.append(it)
        if sort == "new":
            items.sort(key=lambda i: i["created_at"], reverse=True)
        else:
            items.sort(key=lambda i: i["created_at"], reverse=True)  # stable: newest first inside equal popularity
            items.sort(key=lambda i: -int(i.get("stars") or 0))
        return web.json_response({"ok": True, "items": items[:400]}, headers={"Cache-Control": "private, max-age=30"})

    async def trend_unpublish(self, request):
        """The author takes an own approved work out of Trends (approved -> none)."""
        uid, token = await self.session(request)
        if uid is None:
            return web.json_response({"ok": False, "error": "Войдите."}, status=401)
        if not self.writes_ok(request, token):
            return web.json_response({"ok": False, "error": "Запрос отклонён."}, status=403)
        if not await self.db.unpublish_trend(request.match_info["gid"], user_id=uid):
            return web.json_response({"ok": False, "error": "Не найдено."}, status=404)
        return web.json_response({"ok": True, "status": "none"})

    # ----------------------------------------------------------------- admin: user publications
    async def admin_publications(self, request):
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        rows = [r for r in await self.db.list_user_publications(300) if self.work_file(r)[0]]
        items = []
        for r in rows:
            pub = self.trend_public(r)
            items.append({"id": pub["id"], "kind": pub["kind"], "model": pub["label"], "prompt": r["prompt"][:1500], "category": classify(r["prompt"]),
                          "author": web_label(r["user_id"]), "author_id": int(r["user_id"]), "created_at": r["created_at"].isoformat(),
                          "media_url": pub["media_url"]})
        return web.json_response({"ok": True, "total": len(items), "items": items}, headers={"Cache-Control": "no-store"})

    async def admin_publication_remove(self, request):
        """POST .../unpublish -> approved -> none; DELETE -> approved -> rejected (cannot be re-published)."""
        uid, denied = await self.admin_gate(request, True)
        if denied:
            return denied
        gid, hard = request.match_info["gid"], request.method == "DELETE"
        if not await self.db.unpublish_trend(gid, reject=hard):
            return web.json_response({"ok": False, "error": "Не найдено."}, status=404)
        await self.db.audit(uid, "user_publication_deleted" if hard else "user_publication_unpublished", gid, {})
        return web.json_response({"ok": True})

    # ----------------------------------------------------------------- admin: support requests
    async def admin_support_list(self, request):
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        status = request.query.get("status")
        rows, new = await self.db.list_support_requests(status if status in ("new", "in_progress", "done", "rejected") else None)
        return web.json_response({"ok": True, "new": new, "items": [
            {"id": int(r["id"]), "kind": r["kind"], "text": r["text"], "status": r["status"], "created_at": r["created_at"].isoformat(),
             "author": web_label(r["user_id"]) if r["user_id"] is not None else "Гость", "author_id": int(r["user_id"]) if r["user_id"] is not None else None} for r in rows]},
            headers={"Cache-Control": "no-store"})

    async def admin_support_status(self, request):
        uid, denied = await self.admin_gate(request, True)
        if denied:
            return denied
        try:
            status = (await request.json()).get("status")
            ok = isinstance(status, str) and request.match_info["rid"].isdigit() and await self.db.set_support_status(request.match_info["rid"], status)
        except Exception:
            ok = False
        return web.json_response({"ok": bool(ok)}, status=200 if ok else 400)

    # ----------------------------------------------------------------- admin: spend limits and provider budget
    async def admin_limits_get(self, request):
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        conf = await self.db.get_settings("limit_disabled", "hourly_limit", "limit_topup_rub", "daily_provider_budget_usd")
        base = self.guard.user_cr_per_hour if self.guard is not None else 5000
        return web.json_response({"ok": True, "hourly_limit": int(conf.get("hourly_limit") or base), "limit_disabled": conf.get("limit_disabled") == "1",
                                  "topup_rub": float(conf.get("limit_topup_rub") or 499),
                                  "daily_budget_usd": float(conf.get("daily_provider_budget_usd") or os.getenv("DAILY_PROVIDER_BUDGET_USD", "0") or 0)},
                                 headers={"Cache-Control": "no-store"})

    async def admin_limits_set(self, request):
        uid, denied = await self.admin_gate(request, True)
        if denied:
            return denied
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
            if "hourly_limit" in body:
                v = int(body["hourly_limit"])
                if not 100 <= v <= 10_000_000:
                    raise ValueError
                await self.db.set_setting("hourly_limit", v)
            if "topup_rub" in body:
                v = float(body["topup_rub"])
                if not 0 <= v <= 10_000_000:
                    raise ValueError
                await self.db.set_setting("limit_topup_rub", v)
            if "limit_disabled" in body:
                await self.db.set_setting("limit_disabled", "1" if body["limit_disabled"] is True else "0")
            if "daily_budget_usd" in body:
                v = float(body["daily_budget_usd"])
                if not 0 <= v <= 1_000_000:
                    raise ValueError
                await self.db.set_setting("daily_provider_budget_usd", v)
            if body.get("exempt_user") not in (None, ""):
                target = parse_account(body["exempt_user"])
                if target is None:
                    raise ValueError
                await self.db.exempt_user(target, uid, on=body.get("exempt_on", True) is not False)
        except (ValueError, TypeError, OverflowError):
            return web.json_response({"ok": False, "error": "Некорректное значение."}, status=400)
        await self.db.audit(uid, "limits_changed", "limits", {k: v for k, v in body.items() if k != "exempt_user"})
        return await self.admin_limits_get(request)

    # ----------------------------------------------------------------- admin: live price reconciliation (Tokenomics V2.1)
    DRIFT_PCT = 5   # a credit price that differs by this many percent (or more) from the live recalculation is highlighted

    async def pricing_table(self, snap):
        """One row per sellable model: the current DB price (API USD + credits) against the live-recalculated one."""
        cbr = Decimal(str(snap.get("cbr_usd") or "0")) or await get_usd_rub()
        catalog, media = await openrouter_pricing.get_catalog(), await openrouter_pricing.get_media_catalog()
        rows = []
        for spec in mc.CATALOG:
            if spec.kind in ("edit", "voice"):
                continue
            cur = await mc.quote(spec, catalog, cbr, media)
            live_usd, source = None, None
            if spec.kind == "text":
                rates = provider_prices.live_text_rates(spec, snap)
                if rates:
                    live_usd, source = pricing.start_cost_usd(rates) + spec.request_usd, "OpenRouter"
                    live_credits = pricing.text_price(live_usd, cbr, spec.category)
            else:
                live_usd = provider_prices.live_flat_usd(spec, snap)
                source = {"fal": "fal.ai", "suno": "Kie.ai"}.get(spec.provider, "OpenRouter")
                if live_usd is not None:
                    live_usd += pricing.ref_surcharge_usd(spec.ref_input_usd, 0)
                    live_credits = pricing.fixed_price(live_usd, cbr, spec.category)
            row = {"key": spec.key, "name": spec.title + (f" · {spec.duration} с" if spec.kind == "video" else ""), "category": spec.category,
                   "provider": source or self.provider_of(spec.model), "db_usd": float(cur.api_usd), "db_credits": cur.credits,
                   "live_usd": None, "live_credits": None, "drift_pct": None, "drift": False}
            if live_usd is not None:
                drift = (live_credits - cur.credits) / cur.credits * 100 if cur.credits else 0
                row.update(live_usd=float(live_usd), live_credits=live_credits, drift_pct=round(drift, 1), drift=abs(drift) >= self.DRIFT_PCT)
            rows.append(row)
        return rows

    async def pricing_payload(self, snap):
        return {"ok": True, "cbr_usd": float(snap.get("cbr_usd") or 0), "synced_at": snap.get("synced_at"), "errors": snap.get("errors") or [],
                "credit_rub": float(pricing.NET_RUB_PER_CREDIT), "rows": await self.pricing_table(snap)}

    async def admin_pricing(self, request):
        """GET /api/admin/pricing: CBR rate, last sync time and the reconciliation table (cached snapshot, no provider calls when fresh)."""
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        return web.json_response(await self.pricing_payload(await provider_prices.fetch_live_provider_prices()), headers={"Cache-Control": "no-store"})

    async def admin_pricing_sync(self, request):
        """POST /api/admin/pricing/sync: re-read the CBR rate and the OpenRouter / fal.ai / Kie.ai tariffs now (CSRF-checked admin write)."""
        uid, denied = await self.admin_gate(request, True)
        if denied:
            return denied
        snap = await provider_prices.fetch_live_provider_prices(force=True)
        await self.db.audit(uid, "pricing_sync", "pricing", {"cbr_usd": snap.get("cbr_usd"), "errors": snap.get("errors") or []})
        return web.json_response(await self.pricing_payload(snap), headers={"Cache-Control": "no-store"})

    # ----------------------------------------------------------------- admin: provider spend and margin
    async def admin_finance(self, request):
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        summary = await self.daily_report_data(dt.datetime.now(MSK))
        total = await self.db.day_totals(dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc), dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1))
        sums = self.provider_sums(total["models"])
        extra = {}
        try:
            extra = await self.finance_charts()
        except Exception:
            log.warning("finance charts are unavailable", exc_info=True)
        return web.json_response({"ok": True, "today": summary, "all_time": {**sums, "spent_credits": total["spent_credits"],
                                  "margin_usd": round(total["spent_credits"] * float(pricing.NET_RUB_PER_CREDIT) / float(await get_usd_rub()) - sums["total_usd"], 4)}, **extra},
                                 headers={"Cache-Control": "no-store"})

    async def admin_finance_csv(self, request):
        """GET /api/admin/finance-report.csv?from=YYYY-MM-DD&to=YYYY-MM-DD (default: last 30 Moscow days, at most 366): per day revenue (RUB),
        coins spent, provider USD / RUB at the CBR rate, estimated margin, then a per-model summary. UTF-8 with BOM for Excel."""
        uid, denied = await self.admin_gate(request, False)
        if denied:
            return denied
        import csv
        import io
        today = dt.datetime.now(MSK).replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            end = dt.datetime.strptime(request.query["to"], "%Y-%m-%d").replace(tzinfo=MSK) if request.query.get("to") else today
            start = dt.datetime.strptime(request.query["from"], "%Y-%m-%d").replace(tzinfo=MSK) if request.query.get("from") else end - dt.timedelta(days=29)
        except ValueError:
            return web.json_response({"ok": False, "error": "Некорректная дата."}, status=400)
        if start > end or (end - start).days > 365:
            return web.json_response({"ok": False, "error": "Период: от 1 до 366 дней."}, status=400)
        rate = float(await get_usd_rub())
        rows = await self.db.finance_rows(start, end + dt.timedelta(days=1))
        names = {}
        for spec in mc.CATALOG:
            names.setdefault(spec.model, spec.title)
        days, models = {}, {}
        for day, model, usd, credits in rows:
            d = days.setdefault(day, {"or": 0.0, "fal": 0.0, "kie": 0.0, "credits": 0})
            d[{"fal": "fal", "kie": "kie"}.get(self.provider_of(model), "or")] += usd
            d["credits"] += credits
            m = models.setdefault(model, {"usd": 0.0, "credits": 0})
            m["usd"] += usd
            m["credits"] += credits

        def cell(value):  # spreadsheet formula injection guard for text from the catalog / provider
            value = str(value)
            return "'" + value if value and value[0] in "=+-@\t\r" else value
        out = io.StringIO()
        w = csv.writer(out, delimiter=";", lineterminator="\r\n")
        w.writerow(["Дата", "Выручка, ₽", "Списано монеток", "OpenRouter, $", "fal.ai, $", "Kie.ai, $", "Расходы всего, $", "Расходы всего, ₽", "Маржа, ₽", "Курс ЦБ USD/RUB"])
        n = (end - start).days + 1
        for i in range(n):
            day = (start + dt.timedelta(days=i)).date()
            d = days.get(day, {"or": 0.0, "fal": 0.0, "kie": 0.0, "credits": 0})
            revenue = d["credits"] * 0.5
            cost_usd = d["or"] + d["fal"] + d["kie"]
            w.writerow([day.isoformat(), f"{revenue:.2f}", d["credits"], f"{d['or']:.4f}", f"{d['fal']:.4f}", f"{d['kie']:.4f}", f"{cost_usd:.4f}", f"{cost_usd * rate:.2f}",
                        f"{revenue - cost_usd * rate:.2f}", f"{rate:.4f}"])
        w.writerow([])
        w.writerow(["Модель", "Провайдер", "Списано монеток", "Расходы, $", "Расходы, ₽"])
        for model, v in sorted(models.items(), key=lambda x: -x[1]["usd"]):
            w.writerow([cell(names.get(model) or model), {"fal": "fal.ai", "kie": "Kie.ai"}.get(self.provider_of(model), "OpenRouter"), v["credits"], f"{v['usd']:.4f}", f"{v['usd'] * rate:.2f}"])
        w.writerow([])
        w.writerow(["Выручка оценочная: монетка = 0,50 ₽ нетто; расходы по ledger (часть — оценки, не счета провайдеров)."])
        body = "\ufeff" + out.getvalue()
        await self.db.audit(uid, "finance_report_csv", "finance", {"from": start.date().isoformat(), "to": end.date().isoformat()})
        return web.Response(body=body.encode("utf-8"), headers={"Content-Type": "text/csv; charset=utf-8", "Cache-Control": "no-store",
                            "Content-Disposition": f'attachment; filename="gptstudio_finance_{start.date()}_{end.date()}.csv"'})

    SERIES_DAYS, RANK_DAYS, RANK_TOP = 14, 30, 10

    async def finance_charts(self):
        """Chart data for the admin panel: provider USD (OpenRouter / fal.ai) and the estimated margin per day, and the top models by spend.
        Margin = coins spent x 0.50 RUB / CBR rate - provider USD (an estimate: estimated provider costs are not exact invoices)."""
        now = dt.datetime.now(MSK)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        rate = float(await get_usd_rub())
        rows = await self.db.finance_rows(today - dt.timedelta(days=self.RANK_DAYS - 1), today + dt.timedelta(days=1))
        days = {(today - dt.timedelta(days=i)).date(): {"openrouter_usd": 0.0, "fal_usd": 0.0, "kie_usd": 0.0, "spent_credits": 0} for i in range(self.SERIES_DAYS - 1, -1, -1)}
        by_model = {}
        names = {}
        for spec in mc.CATALOG:
            names.setdefault(spec.model, spec.title)
        for day, model, usd, credits in rows:
            if day in days:
                days[day][{"fal": "fal_usd", "kie": "kie_usd"}.get(self.provider_of(model), "openrouter_usd")] += usd
                days[day]["spent_credits"] += credits
            item = by_model.setdefault(model, {"usd": 0.0, "credits": 0})
            item["usd"] += usd
            item["credits"] += credits
        series = []
        for day, v in days.items():
            total = v["openrouter_usd"] + v["fal_usd"] + v["kie_usd"]
            series.append({"day": day.isoformat(), "openrouter_usd": round(v["openrouter_usd"], 4), "fal_usd": round(v["fal_usd"], 4), "kie_usd": round(v["kie_usd"], 4), "total_usd": round(total, 4),
                           "spent_credits": v["spent_credits"], "margin_usd": round(v["spent_credits"] * 0.5 / rate - total, 4)})
        ranked = sorted(((m, v) for m, v in by_model.items() if m != "—" and (v["usd"] > 0 or v["credits"] > 0)), key=lambda x: (-x[1]["usd"], -x[1]["credits"]))[:self.RANK_TOP]
        models = [{"model": m, "name": names.get(m) or str(m).split("/")[-1], "usd": round(v["usd"], 4), "credits": v["credits"],
                   "provider": self.provider_of(m)} for m, v in ranked]
        return {"series": series, "models": models}

    # ----------------------------------------------------------------- shared helpers
    @staticmethod
    def provider_of(model):
        spec = mc.ALL.get(model)
        if spec is not None and getattr(spec, "provider", "") == "suno":
            return "kie"  # Suno is served through Kie.ai
        if spec is not None and (getattr(spec, "provider", "") == "fal" or getattr(spec, "kind", "") in ("music", "voice")):
            return "fal"
        return "fal" if re.match(r"(fal-ai|kling|blackforestlabs|bytedance)/", str(model or "")) else "openrouter"

    def provider_sums(self, models):
        out = {"openrouter_usd": 0.0, "fal_usd": 0.0, "kie_usd": 0.0, "estimated_usd": 0.0}
        for model, usd, est in models:
            out[{"fal": "fal_usd", "kie": "kie_usd"}.get(self.provider_of(model), "openrouter_usd")] += usd
            out["estimated_usd"] += est
        out["total_usd"] = out["openrouter_usd"] + out["fal_usd"] + out["kie_usd"]
        return {k: round(v, 4) for k, v in out.items()}

    async def daily_report_data(self, now_msk):
        """Totals for the Moscow calendar day of `now_msk`: top-ups, coins spent, provider USD (OpenRouter / fal.ai), estimated margin."""
        start = now_msk.replace(hour=0, minute=0, second=0, microsecond=0)
        totals = await self.db.day_totals(start, start + dt.timedelta(days=1))
        sums = self.provider_sums(totals["models"])
        usd_rub = await get_usd_rub()
        income_rub = totals["topup_stars"] * float(pricing.star_rub_rate(usd_rub))
        revenue_usd = totals["spent_credits"] * float(pricing.NET_RUB_PER_CREDIT) / float(usd_rub)  # a coin is worth 0.10 RUB (pricing.NET_RUB_PER_CREDIT)
        return {"day": start.date().isoformat(), "topup_stars": totals["topup_stars"], "topup_rub": round(income_rub, 2),
                "spent_credits": totals["spent_credits"], **sums, "margin_usd": round(revenue_usd - sums["total_usd"], 4)}
