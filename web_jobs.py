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

import video_stitch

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
STITCH_TIMEOUT = 300  # extra time for ffmpeg frame extraction / concatenation of a long video


def fingerprint(form, image_hashes=()):
    keys = ("action", "model", "prompt", "edit_tier", "edit_preset")
    body = {k: form.get(k) for k in keys}
    if form.get("lyrics"):
        body["lyrics"] = form["lyrics"]
    if form.get("ratio"):
        body["ratio"] = form["ratio"]
    for extra in ("count", "duration"):
        if form.get(extra):
            body[extra] = form[extra]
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
        units = self.units(spec, form)
        if units is None:
            return 400, {"ok": False, "error": "Эта длительность недоступна для выбранной модели."}
        if units > 1 and getattr(spec, "kind", None) == "video" and not video_stitch.available():
            return 503, {"ok": False, "error": "Длинное видео временно недоступно."}
        q = await self.backend.quote(spec)
        if not q.available:
            return 409, {"ok": False, "error": "Эта модель сейчас недоступна. Выбери другую."}
        total = q.credits * units
        if self.guard is not None and await self.guard.user_over_limit(uid, total):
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
                          "lyrics": form.get("lyrics") or None, "count": form.get("count") or 1, "duration": form.get("duration") or None}}
        try:
            state, row = await self.db.create_job(uid, job, total, self.label(spec, form), paid_only=paid_only)
        except Exception:
            self._drop_inputs(keys)
            raise
        if state != "created":
            self._drop_inputs(keys)
        if state == "funds":
            return 402, {"ok": False, "error": f"Недостаточно кредитов: нужно {total}."}
        if state == "conflict":
            return 409, {"ok": False, "error": "Этот запрос уже принят с другими параметрами."}
        if state == "busy":
            return 429, {"ok": False, "error": aa.ERR_BUSY}
        if state == "created":
            self._enqueue(row["id"])
        return 202, {"ok": True, "generation_id": str(row["id"]), "status": row["status"]}

    @staticmethod
    def units(spec, form):
        """How many priced units the request holds: photos in a batch (1..4) or 10 s segments of a long video; None = invalid."""
        kind = getattr(spec, "kind", None)
        if form["action"] == "photo_edit" or kind == "image":
            count = form.get("count") or 1
            return count if 1 <= count <= mc.MAX_IMAGE_COUNT else None
        if kind == "video":
            return mc.video_units(spec, form.get("duration"))
        return 1 if not form.get("count") and not form.get("duration") else None

    @staticmethod
    def label(spec, form):
        if form["action"] == "photo_edit":
            return f"Фоторедактор · {spec.title} · {mc.EDIT_ACTIONS[form['edit_preset']][0]}"
        name = {"image": "Фото", "video": "Видео", "music": "Музыка"}.get(spec.kind, "AI-запрос") + f" · {spec.title}"
        if spec.kind == "image" and (form.get("count") or 1) > 1:
            name += f" ×{form['count']}"
        if spec.kind == "video" and (form.get("duration") or 0) > 10:
            name += f" · {form['duration']} сек"
        return name

    def _drop_inputs(self, keys):
        for item in keys:
            self.storage.delete(item["key"])

    # ------------------------------------------------------------------ execution
    async def execute(self, job):
        spec = mc.ALL.get(job["model_slot"]) or mc.TEXT_BY_KEY.get(job["model_slot"]) or mc.EDIT_TIERS.get(job["model_slot"])
        params = job["params"] if isinstance(job["params"], dict) else {}
        form = {"action": job["action"], "edit_preset": params.get("edit_preset"), "edit_tier": params.get("edit_tier"),
                "count": params.get("count"), "duration": params.get("duration")}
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
        if getattr(spec, "kind", None) == "video":
            segments = mc.video_units(spec, (job.get("params") or {}).get("duration")) or 1
            return JOB_TIMEOUTS["video"] * segments + (STITCH_TIMEOUT if segments > 1 else 0)
        return JOB_TIMEOUTS.get(getattr(spec, "kind", None), JOB_TIMEOUTS["text"])

    async def _provide(self, job, spec, q, params):
        prompt = job["prompt"]
        count = params.get("count") or 1
        if job["action"] == "generate" and spec.kind == "image":
            if count > 1:
                return await self._batch(job, q, count, lambda: self.backend.image(q.model, prompt, params.get("ratio") or "1:1"))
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
            units = mc.video_units(spec, params.get("duration")) or 1
            if units > 1:
                return await self._long_video(job, spec, q, prompt, extra, units)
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
            if count > 1:
                return await self._batch(job, q, count, lambda: self.backend.edit(q.model, system, photos))
            out = await self.backend.edit(q.model, system, photos)
            return self._media(out.data, "image/png", out.filename, q, None, q.credits)
        text, usd, estimated, final = await self.backend.text(job["user_id"], spec, q, prompt)
        stored = {"text": text, "final": final}
        return {"stored": stored, "usd": usd, "estimated": estimated, "model": q.model}

    @staticmethod
    def _cap(job, credits):
        """Never settle above what was reserved for this job (the price may have moved since submit)."""
        return min(credits, int(job["reserved_paid"]) + int(job["reserved_bonus"]))

    async def _batch(self, job, q, count, make):
        """`count` parallel generations of one photo model. Reserved for all, charged only for the finished ones
        (the capture returns the rest to the exact balances); all failed -> AIError -> full refund."""
        results = await asyncio.gather(*(make() for _ in range(count)), return_exceptions=True)
        outs = [r for r in results if not isinstance(r, BaseException)]
        for r in results:
            if isinstance(r, asyncio.CancelledError):
                raise r
        if not outs:
            failure = next((r for r in results if isinstance(r, AIError)), None)
            raise failure or AIError("batch failed")
        if len(outs) < count:
            log.warning("web batch: %s of %s photos finished", len(outs), count)
        files, usd, estimated = [], 0, False
        for out in outs:
            mime = self._sniff(out.data, "image/png")
            files.append({"key": self.storage.save(out.data, mime), "mime": mime, "name": out.filename})
            reported = getattr(out, "api_usd", None)
            usd += reported or q.api_usd
            estimated = estimated or not reported
        return {"stored": {"files": files, "final": self._cap(job, q.credits * len(outs))}, "usd": usd, "estimated": estimated, "model": q.model}

    async def _long_video(self, job, spec, q, prompt, extra, units):
        """20/30/60 s = 2/3/6 chained 10 s segments: the last frame of a segment starts the next one, ffmpeg joins the result.
        A break after >=1 finished segment delivers the finished part and charges only for it."""
        parts, usd, estimated, error = [], 0, False, None
        for index in range(units):
            try:
                out = await asyncio.wait_for(self.backend.video(q.model, prompt, spec.duration, spec.resolution, **extra), JOB_TIMEOUTS["video"])
                parts.append(out.data)
                reported = getattr(out, "api_usd", None)
                usd += reported or q.api_usd
                estimated = estimated or not reported
                if index < units - 1:
                    extra = {"first_frame": await video_stitch.last_frame(out.data)}
            except Exception as caught:  # a segment (or the frame extraction) failed: keep what is finished
                error = caught
                log.warning("long video stopped at segment %s of %s: %s", index + 1, units, type(caught).__name__)
                break
        if not parts:
            raise error if isinstance(error, AIError) else AIError("video failed")
        done = len(parts)
        try:
            video = await video_stitch.concat(parts) if done > 1 else parts[0]
        except Exception:
            log.warning("long video concat failed; delivering the first segment")
            video, done = parts[0], 1
        key = self.storage.save(video, "video/mp4")
        stored = {"files": [{"key": key, "mime": "video/mp4", "name": "video.mp4"}], "final": self._cap(job, q.credits * done)}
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
                           {"action": job["action"], "edit_preset": (job["params"] or {}).get("edit_preset"),
                            "count": (job["params"] or {}).get("count"), "duration": (job["params"] or {}).get("duration")})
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
