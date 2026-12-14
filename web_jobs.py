"""Browser generations: durable job -> Reserve -> provider -> private save -> Capture / Refund. No Telegram Bot API involved.

The provider backend (main.py) is injected, so every step is testable with mocks and paid APIs are never called in tests.
State machine: queued -> running -> succeeded | failed(refunded) ; unknown outcome -> reconciliation (never refunded blindly,
never re-sent to the provider). A saved result whose capture failed is finalised again WITHOUT another provider call.
"""
import asyncio
import hashlib
import json
import logging
import uuid

import anti_abuse as aa
import fal_client
import models_catalog as mc
import moderation
from ai_provider import AIError

log = logging.getLogger(__name__)
MAX_QUEUE = 50
WORKERS = 3
SAFE_ERROR = "Не удалось выполнить запрос. Кредиты возвращены."
# Hard ceilings per provider call (slightly above the provider's own timeouts): a hung call is cancelled and the reservation refunded.
JOB_TIMEOUTS = {"text": 90, "image": 150, "edit": 150, "video": 600, "music": 360}


def fingerprint(form, image_hashes=()):
    keys = ("action", "model", "prompt", "edit_tier", "edit_preset")
    body = {k: form.get(k) for k in keys}
    if form.get("lyrics"):
        body["lyrics"] = form["lyrics"]
    if form.get("ratio"):
        body["ratio"] = form["ratio"]
    body["images"] = list(image_hashes)
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class WebJobs:
    def __init__(self, db, storage, backend, guard=None):
        self.db, self.storage, self.backend, self.guard = db, storage, backend, guard
        self.queue = asyncio.Queue(maxsize=MAX_QUEUE)
        self.tasks = []

    # ------------------------------------------------------------------ lifecycle
    async def start(self):
        for row in await self.db.unfinished_jobs():
            await self.recover(row)
        self.tasks = [asyncio.create_task(self._worker()) for _ in range(WORKERS)]
        self.tasks.append(asyncio.create_task(self._sweeper()))

    async def stop(self):
        for task in self.tasks:
            task.cancel()

    async def recover(self, job):
        """After a restart: queued jobs never reached the provider (safe to run); a stored result is only re-settled;
        running jobs without a result have an unknown provider outcome -> reconciliation (no resend, no blind refund)."""
        result = job.get("result") if isinstance(job.get("result"), dict) else None
        if job["status"] == "queued":
            self._enqueue(job["id"])
        elif result and "final" in result:
            await self._settle(job, result)
        elif job["status"] == "running":
            await self.db.mark_reconciliation(job["id"])

    async def _sweeper(self):
        while True:
            try:
                await asyncio.get_running_loop().run_in_executor(None, self.storage.sweep)
            except Exception:
                log.warning("storage sweep failed")
            await asyncio.sleep(6 * 3600)

    def _enqueue(self, job_id):
        self.queue.put_nowait(str(job_id))

    async def _worker(self):
        while True:
            job_id = await self.queue.get()
            try:
                job = await self.db.claim_job(job_id)
                if job:
                    await self.execute(job)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("web job crashed")  # stays 'running' -> reconciliation after restart
            finally:
                self.queue.task_done()

    # ------------------------------------------------------------------ submit
    def resolve(self, form):
        action = form["action"]
        if action == "photo_edit":
            return mc.EDIT_TIERS[form["edit_tier"]], True
        if action == "generate":
            return mc.ALL[form["model"]], True
        return mc.TEXT_BY_KEY[form["model"]], mc.TEXT_BY_KEY[form["model"]].paid_only

    async def submit(self, uid, form):
        if not self.backend.available() or not self.storage.root:
            return 503, {"ok": False, "error": "Генерация временно недоступна."}
        if self.queue.full():
            return 503, {"ok": False, "error": "Сервис перегружен, попробуйте позже."}
        prompt = form.get("prompt") or ""
        if len(prompt) > aa.prompt_limit(form["action"]):
            return 400, {"ok": False, "error": f"Слишком длинный запрос (до {aa.prompt_limit(form['action'])} символов)."}
        spec, paid_only = self.resolve(form)
        if mc.needs_fal(spec) and not fal_client.enabled():
            return 503, {"ok": False, "error": fal_client.UNAVAILABLE}
        heavy = form["action"] == "photo_edit" or getattr(spec, "kind", None) in aa.AbuseGuard.HEAVY_KINDS
        if heavy and self.guard is not None and await self.guard.heavy_paused():
            return 503, {"ok": False, "error": aa.ERR_OVERLOAD}
        if not await moderation.is_allowed((form.get("prompt") or "") + "\n" + (form.get("lyrics") or ""), visual=form["action"] in ("generate", "photo_edit")):
            return 422, {"ok": False, "error": moderation.BLOCK_MESSAGE}
        q = await self.backend.quote(spec)
        if not q.available:
            return 409, {"ok": False, "error": "Эта модель сейчас недоступна. Выбери другую."}
        if self.guard is not None and await self.guard.user_over_limit(uid, q.credits):
            return 429, {"ok": False, "error": aa.ERR_USER_LIMIT.format(limit=self.guard.user_cr_per_hour)}
        images = []
        for data, _ in form.get("images") or []:
            try:  # real signature (JPEG/PNG/WEBP), <=10 MB, longer side <=2048 px — before anything is stored or billed
                images.append(await asyncio.to_thread(aa.shrink_image, data))
            except aa.ImageRejected as error:
                return 400, {"ok": False, "error": str(error)}
        hashes = [hashlib.sha256(data).hexdigest() for data, _ in images]
        keys = [{"key": self.storage.save(data, mime), "mime": mime} for data, mime in images]
        job = {"id": str(uuid.uuid4()), "request_id": form["request_id"], "fingerprint": fingerprint(form, hashes),
               "action": form["action"], "model_slot": spec.key, "actual_model": q.model, "prompt": form["prompt"],
               "params": {"inputs": keys, "edit_tier": form.get("edit_tier"), "edit_preset": form.get("edit_preset"), "ratio": form.get("ratio"),
                          "lyrics": form.get("lyrics") or None}}
        try:
            state, row = await self.db.create_job(uid, job, q.credits, self.label(spec, form), paid_only=paid_only)
        except Exception:
            self._drop_inputs(keys)
            raise
        if state != "created":
            self._drop_inputs(keys)
        if state == "funds":
            return 402, {"ok": False, "error": f"Недостаточно кредитов: нужно {q.credits}."}
        if state == "conflict":
            return 409, {"ok": False, "error": "Этот запрос уже принят с другими параметрами."}
        if state == "busy":
            return 429, {"ok": False, "error": aa.ERR_BUSY}
        if state == "created":
            self._enqueue(row["id"])
        return 202, {"ok": True, "generation_id": str(row["id"]), "status": row["status"]}

    @staticmethod
    def label(spec, form):
        if form["action"] == "photo_edit":
            return f"Фоторедактор · {spec.title} · {mc.EDIT_ACTIONS[form['edit_preset']][0]}"
        return {"image": "Фото", "video": "Видео", "music": "Музыка"}.get(spec.kind, "AI-запрос") + f" · {spec.title}"

    def _drop_inputs(self, keys):
        for item in keys:
            self.storage.delete(item["key"])

    # ------------------------------------------------------------------ execution
    async def execute(self, job):
        spec = mc.ALL.get(job["model_slot"]) or mc.TEXT_BY_KEY.get(job["model_slot"]) or mc.EDIT_TIERS.get(job["model_slot"])
        params = job["params"] if isinstance(job["params"], dict) else {}
        form = {"action": job["action"], "edit_preset": params.get("edit_preset"), "edit_tier": params.get("edit_tier")}
        label = self.label(spec, form) if spec else "AI"
        try:
            q = await self.backend.quote(spec)
            result = await asyncio.wait_for(self._provide(job, spec, q, params), self._timeout(job, spec))
        except asyncio.TimeoutError:
            log.warning("web job provider timeout")
            await self.db.finalize_job_failure(job, SAFE_ERROR, label)  # Release: the reservation goes back to the user
            self._cleanup_inputs(params)
            return
        except AIError as error:
            log.warning("web job provider error: %s", type(error).__name__)
            await self.db.finalize_job_failure(job, SAFE_ERROR, label)
            self._cleanup_inputs(params)
            return
        except asyncio.CancelledError:
            raise  # shutdown mid-call: outcome unknown -> reconciliation on restart
        except Exception:
            log.exception("web job failed before a result existed")
            await self.db.finalize_job_failure(job, SAFE_ERROR, label)
            self._cleanup_inputs(params)
            return
        self._cleanup_inputs(params)
        await self._settle(job, result["stored"], api=result)

    @staticmethod
    def _timeout(job, spec):
        if job["action"] == "photo_edit":
            return JOB_TIMEOUTS["edit"]
        return JOB_TIMEOUTS.get(getattr(spec, "kind", None), JOB_TIMEOUTS["text"])

    async def _provide(self, job, spec, q, params):
        prompt = job["prompt"]
        if job["action"] == "generate" and spec.kind == "image":
            out = await self.backend.image(q.model, prompt, params.get("ratio") or "1:1")
            return self._media(out.data, "image/png", out.filename, q, getattr(out, "api_usd", None), q.credits)
        if job["action"] == "generate" and spec.kind == "music":
            out = await self.backend.music(prompt, params.get("lyrics") or "", spec.duration)
            return self._media(out.data, "audio/mpeg", out.filename, q, getattr(out, "api_usd", None), q.credits)
        if job["action"] == "generate":
            frames = []
            for item in params.get("inputs", [])[:1]:
                data = self.storage.read(item["key"])
                if data is None:
                    raise AIError("Стартовый кадр недоступен.")
                frames.append((data, item["mime"]))
            extra = {"first_frame": frames[0]} if frames else {}
            out = await self.backend.video(q.model, prompt, spec.duration, spec.resolution, **extra)
            return self._media(out.data, "video/mp4", out.filename, q, getattr(out, "api_usd", None), q.credits)
        if job["action"] == "photo_edit":
            label, system, _ = mc.EDIT_ACTIONS[params["edit_preset"]]
            if prompt:
                system += "\n\nUser instruction: " + prompt
            photos = []
            for item in params.get("inputs", []):
                data = self.storage.read(item["key"])
                if data is None:
                    raise AIError("Исходное фото недоступно.")
                photos.append((data, item["mime"]))
            if len(photos) > 1:
                system += "\n\nTwo images are provided: the first is the main one; use the second as the user's instruction requires."
            out = await self.backend.edit(q.model, system, photos)
            return self._media(out.data, "image/png", out.filename, q, None, q.credits)
        text, usd, estimated, final = await self.backend.text(job["user_id"], spec, q, prompt)
        stored = {"text": text, "final": final}
        return {"stored": stored, "usd": usd, "estimated": estimated, "model": q.model}

    def _media(self, data, mime, filename, q, reported_usd, final):
        mime = self._sniff(data, mime)
        if mime == "audio/wav" and filename.endswith(".mp3"):
            filename = filename[:-4] + ".wav"
        key = self.storage.save(data, mime)
        usd = reported_usd or q.api_usd
        return {"stored": {"files": [{"key": key, "mime": mime, "name": filename}], "final": final},
                "usd": usd, "estimated": not reported_usd, "model": q.model}

    @staticmethod
    def _sniff(data, default):
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if data[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        if data[4:8] == b"ftyp":
            return "video/mp4"
        if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            return "audio/wav"
        return default

    def _cleanup_inputs(self, params):
        self._drop_inputs(params.get("inputs", []))

    async def _settle(self, job, stored, api=None):
        """Persist the outcome, then capture + 'succeeded' atomically. A failure here leaves a reconciliation job whose
        stored result is settled again later; the provider is never called twice."""
        label = self.label(mc.ALL.get(job["model_slot"]) or mc.TEXT_BY_KEY.get(job["model_slot"]) or mc.EDIT_TIERS[job["model_slot"]],
                           {"action": job["action"], "edit_preset": (job["params"] or {}).get("edit_preset")})
        paid_only = True if job["action"] != "text_request" else mc.TEXT_BY_KEY[job["model_slot"]].paid_only
        try:
            if api is not None:
                await self.db.save_job_result(job["id"], stored, api_usd=api["usd"], estimated=api["estimated"], actual_model=api["model"])
            await self.db.finalize_job_success(job, stored["final"], label, paid_only=paid_only)
            if job["action"] == "text_request" and stored.get("text"):
                try:
                    await self.db.save_exchange(job["user_id"], job["prompt"], stored["text"], kind="ai", model_slot=job["model_slot"])
                except Exception:
                    log.warning("web chat context was not saved")
        except Exception:
            log.exception("web job settlement failed; reconciliation")
            await self.db.mark_reconciliation(job["id"], "settlement pending")
