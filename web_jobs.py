"""Browser generations: durable job -> Reserve -> provider -> private save -> Capture / Refund. No Telegram Bot API involved.

The provider backend (main.py) is injected, so every step is testable with mocks and paid APIs are never called in tests.
State machine: queued -> running -> succeeded | failed(refunded) ; unknown outcome -> reconciliation (never refunded blindly,
never re-sent to the provider). A saved result whose capture failed is finalised again WITHOUT another provider call.
"""
import asyncio
import copy
import dataclasses
import datetime
import hashlib
import inspect
import json
import logging
import os
import uuid

import video_stitch

import anti_abuse as aa
import fal_client
import models_catalog as mc
import moderation
from ai_provider import AIError, UnknownOutcome

log = logging.getLogger(__name__)
# PostgreSQL is the queue (generation_jobs.status='queued'); the asyncio queues are unbounded wake-up hints, so nothing can fail
# with QueueFull after the credits were reserved. Queue capacity is enforced inside create_job, in the reserving transaction.
FAST_WORKERS = 3          # text / single photos: never wait behind video
HEAVY_WORKERS = 2         # video (also chained 20/30/60 s), music, photo batches: bounded RAM / disk / ffmpeg pressure
POLL_SECONDS = 5.0        # DB poll when no wake-up hint arrived (missed hint, restart)
RECONCILE_EVERY = 300.0
RECONCILE_MAX_AGE = 2 * 3600   # an unknown outcome unresolved for this long is settled (finished video parts) or refunded
MIN_SEGMENT_SECONDS = 1.0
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


class StitchPending(Exception):
    """All video segments are finished and stored, only the ffmpeg join failed: retried later without calling the AI."""


class WebJobs:
    def __init__(self, db, storage, backend, guard=None):
        self.db, self.storage, self.backend, self.guard = db, storage, backend, guard
        self.queue = asyncio.Queue()        # wake-up hints for fast jobs (ids); unbounded on purpose
        self.heavy_queue = asyncio.Queue()  # hints for video / music / batches
        self.tasks = []
        self._degrade_ids = set()  # jobs whose unfinished video must be delivered as the finished part

    # ------------------------------------------------------------------ lifecycle
    async def start(self):
        for row in await self.db.unfinished_jobs():
            await self.recover(row)
        self.tasks = [asyncio.create_task(self._worker()) for _ in range(FAST_WORKERS)]
        self.tasks += [asyncio.create_task(self._worker(heavy=True)) for _ in range(HEAVY_WORKERS)]
        self.tasks += [asyncio.create_task(self._sweeper()), asyncio.create_task(self._reconciler())]

    async def stop(self):
        """Graceful shutdown: workers are cancelled; a job caught mid-call stays 'running' in PostgreSQL and is recovered
        (resumed / reconciled, never lost, never re-sent) by the next start."""
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks = []

    async def recover(self, job):
        """After a restart: queued jobs never reached the provider (safe to run); a stored result is only re-settled;
        a running job with a persisted provider request id or finished video segments is resumed (polling continues, nothing
        is paid twice); any other running job has an unknown provider outcome -> reconciliation (no resend, no blind refund)."""
        result = job.get("result") if isinstance(job.get("result"), dict) else None
        if job["status"] == "queued":
            self._enqueue(job)
        elif result and "final" in result:
            await self._settle(job, result)
        elif job["status"] in ("running", "reconciliation") and self._resumable(job):
            if await self.db.resume_job(job["id"]):
                job = {**job, "status": "queued"}
                self._enqueue(job)
        elif job["status"] == "running":
            await self.db.mark_reconciliation(job["id"])

    @staticmethod
    def _resumable(job):
        progress = job.get("progress") if isinstance(job.get("progress"), list) else []
        return bool(job.get("provider_task_id") or progress)

    async def _sweeper(self):
        while True:
            try:
                await asyncio.get_running_loop().run_in_executor(None, self.storage.sweep)
            except Exception:
                log.warning("storage sweep failed")
            try:  # reservations that no process owns any more (crash between Reserve and Capture) go back to the user
                recover = getattr(self.db, "recover_stale_reservations", None)
                if recover is not None and await recover():
                    log.warning("refunded stale reservations")
            except Exception:
                log.warning("stale reservation recovery failed")
            await asyncio.sleep(6 * 3600 if self.storage.root else 3600)

    async def _reconciler(self):
        while True:
            await asyncio.sleep(RECONCILE_EVERY)
            try:
                await self.reconcile()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("reconciliation pass failed")

    async def reconcile(self, now=None):
        """Jobs with an unknown provider outcome: resume polling the saved request id (or the missing stitch) while they are
        young; past RECONCILE_MAX_AGE settle the finished video parts, otherwise refund. Returns the number of jobs touched."""
        now = now or datetime.datetime.now(datetime.timezone.utc)
        touched = 0
        for job in await self.db.unfinished_jobs():
            if job["status"] != "reconciliation" or (isinstance(job.get("result"), dict) and "final" in job["result"]):
                continue
            old = (now - job["created_at"]).total_seconds() > RECONCILE_MAX_AGE
            if self._resumable(job) and not old:
                if await self.db.resume_job(job["id"]):
                    self._enqueue({**job, "status": "queued"})
                    touched += 1
            elif old and any(p.get("key") for p in (job.get("progress") or [])):
                if await self.db.resume_job(job["id"]):
                    self._enqueue({**job, "status": "queued", "_degrade": True, "progress": job["progress"]})  # deliver what is finished
                    touched += 1
            elif old:
                params = job["params"] if isinstance(job["params"], dict) else {}
                spec = mc.ALL.get(job["model_slot"]) or mc.TEXT_BY_KEY.get(job["model_slot"]) or mc.EDIT_TIERS.get(job["model_slot"])
                await self.db.finalize_job_failure(job, SAFE_ERROR, self.label(spec, {"action": job["action"], **params}) if spec else "AI")
                self._cleanup_inputs(params)
                touched += 1
        return touched

    def _enqueue(self, job):
        """Wake a worker. Never raises (unbounded queue); the row in PostgreSQL is what makes the job real."""
        params = job.get("params") if isinstance(job, dict) and isinstance(job.get("params"), dict) else {}
        job_id = str(job["id"] if isinstance(job, dict) else job)
        (self.heavy_queue if params.get("lane") == "heavy" else self.queue).put_nowait(job_id)
        if isinstance(job, dict) and job.get("_degrade"):
            self._degrade_ids.add(job_id)

    async def _worker(self, heavy=False):
        queue, lane = (self.heavy_queue, "heavy") if heavy else (self.queue, "fast")
        while True:
            hinted = False
            try:
                try:
                    job_id = await asyncio.wait_for(queue.get(), POLL_SECONDS)
                    hinted = True
                    job = await self.db.claim_job(job_id)
                except asyncio.TimeoutError:
                    claim = getattr(self.db, "claim_next_job", None)
                    job = await claim(lane) if claim else None  # PostgreSQL poll: a missed hint never strands a paid job
                if job:
                    if str(job["id"]) in self._degrade_ids:
                        self._degrade_ids.discard(str(job["id"]))
                        job = {**job, "_degrade": True}
                    await self.execute(job)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("web job crashed")  # stays 'running' -> resumed / reconciled after restart
                await asyncio.sleep(1)
            finally:
                if hinted:
                    queue.task_done()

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
        prompt = form.get("prompt") or ""
        if len(prompt) > aa.prompt_limit(form["action"]):
            return 400, {"ok": False, "error": f"Слишком длинный запрос (до {aa.prompt_limit(form['action'])} символов)."}
        spec, paid_only = self.resolve(form)
        if mc.needs_fal(spec) and not fal_client.enabled():
            return 503, {"ok": False, "error": fal_client.UNAVAILABLE}
        heavy = form["action"] == "photo_edit" or getattr(spec, "kind", None) in (*aa.AbuseGuard.HEAVY_KINDS, "music")  # costs API budget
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
        lane = "heavy" if units > 1 or getattr(spec, "kind", None) in ("video", "music") else "fast"
        job = {"id": str(uuid.uuid4()), "request_id": form["request_id"], "fingerprint": fingerprint(form, hashes),
               "action": form["action"], "model_slot": spec.key, "actual_model": q.model, "prompt": form["prompt"],
               "params": {"inputs": keys, "edit_tier": form.get("edit_tier"), "edit_preset": form.get("edit_preset"), "ratio": form.get("ratio"),
                          "lyrics": form.get("lyrics") or None, "count": form.get("count") or 1, "duration": form.get("duration") or None,
                          # the price and model the user was shown are frozen with the job: execution never charges above them
                          "quote": {"model": q.model, "credits": q.credits, "units": units},
                          "lane": lane}}
        budget = self.guard.budget(total, q.api_usd * units, heavy) if self.guard is not None else None
        try:
            state, row = await self.db.create_job(uid, job, total, self.label(spec, form), paid_only=paid_only, budget=budget)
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
        if state == "limit":
            return 429, {"ok": False, "error": aa.ERR_USER_LIMIT.format(limit=self.guard.user_cr_per_hour)}
        if state in ("budget", "overload"):
            return 503, {"ok": False, "error": aa.ERR_OVERLOAD if state == "budget" else "Сервис перегружен, попробуйте позже."}
        if state == "created":
            self._enqueue(row)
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
        unknown_kind = getattr(spec, "kind", None) in ("video", "music")
        try:
            q = await self.backend.quote(spec)
            pinned = params.get("quote") or {}
            if not self._resumable(job) and (not q.available or (pinned.get("model") and q.model != pinned["model"])):
                raise AIError("model changed since the quote")  # never a silent substitution: the reservation goes back
            result = await asyncio.wait_for(self._provide(job, spec, q, params), self._timeout(job, spec))
        except (UnknownOutcome, StitchPending, asyncio.TimeoutError) as caught:
            if isinstance(caught, asyncio.TimeoutError) and not unknown_kind:
                log.warning("web job provider timeout")
                await self.db.finalize_job_failure(job, SAFE_ERROR, label)  # Release: the reservation goes back to the user
                self._cleanup_inputs(params)
                return
            # the provider may have accepted (and may still finish) the request: never re-send, never refund blindly
            log.warning("web job outcome unknown (%s): reconciliation", type(caught).__name__)
            await self.db.mark_reconciliation(job["id"], "stitch pending" if isinstance(caught, StitchPending) else "unknown provider outcome")
            return
        except AIError as error:
            log.warning("web job provider error: %s", type(error).__name__)
            await self.db.finalize_job_failure(job, SAFE_ERROR, label)
            self._cleanup_inputs(params)
            return
        except asyncio.CancelledError:
            raise  # shutdown mid-call: outcome unknown -> resumed / reconciled on restart
        except Exception:
            log.exception("web job failed before a result existed")
            await self.db.finalize_job_failure(job, SAFE_ERROR, label)
            self._cleanup_inputs(params)
            return
        self._cleanup_inputs(params)
        if await self._settle(job, result["stored"], api=result):
            for key in result.get("segments") or []:
                self.storage.delete(key)  # the stitched file is delivered: the parts are no longer needed

    @staticmethod
    def _timeout(job, spec):
        if job["action"] == "photo_edit":
            return JOB_TIMEOUTS["edit"]
        if getattr(spec, "kind", None) == "video":
            segments = mc.video_units(spec, (job.get("params") or {}).get("duration")) or 1
            return JOB_TIMEOUTS["video"] * segments + (STITCH_TIMEOUT if segments > 1 else 0)
        return JOB_TIMEOUTS.get(getattr(spec, "kind", None), JOB_TIMEOUTS["text"])

    @staticmethod
    def _pin(q, params):
        """Price frozen at acceptance: a quote that rose meanwhile is never charged (a lower one is: the user pays less)."""
        pinned = int((params.get("quote") or {}).get("credits") or 0)
        if not pinned or pinned >= q.credits:
            return q
        try:
            return dataclasses.replace(q, credits=pinned)
        except TypeError:
            clone = copy.copy(q)
            clone.credits = pinned
            return clone

    async def _call(self, fn, *args, on_request=None, resume=None, **kw):
        """Call a provider coroutine; the persistence hook / resume id are passed only when the backend accepts them."""
        parameters = inspect.signature(fn).parameters
        takes = lambda name: name in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())
        if on_request is not None and takes("on_request"):
            kw["on_request"] = on_request
        if resume is not None and takes("resume"):
            kw["resume"] = resume
        return await fn(*args, **kw)

    async def _provide(self, job, spec, q, params):
        q = self._pin(q, params)
        prompt = job["prompt"]
        remember = lambda rid: self.db.set_provider_task(job["id"], rid)
        resume = job.get("provider_task_id") or None
        count = params.get("count") or 1
        if job["action"] == "generate" and spec.kind == "image":
            if count > 1:
                return await self._batch(job, q, count, lambda: self.backend.image(q.model, prompt, params.get("ratio") or "1:1"))
            out = await self.backend.image(q.model, prompt, params.get("ratio") or "1:1")
            return self._media(out.data, "image/png", out.filename, q, getattr(out, "api_usd", None), q.credits)
        if job["action"] == "generate" and spec.kind == "music":
            out = await self._call(self.backend.music, prompt, params.get("lyrics") or "", spec.duration, on_request=remember, resume=resume)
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
            out = await self._call(self.backend.video, q.model, prompt, spec.duration, spec.resolution, on_request=remember, resume=resume, **extra)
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

    async def _check_segment(self, key):
        """ffprobe a stored segment: a real video stream and a sane duration, or the file is removed and the segment is not charged."""
        path = self.storage.path(key)
        try:
            info = await video_stitch.probe(path)
        except video_stitch.StitchError:
            self.storage.delete(key)
            raise AIError("bad video segment") from None
        if not info.get("video") or info.get("duration", 0) < MIN_SEGMENT_SECONDS:
            self.storage.delete(key)
            raise AIError("bad video segment")
        return info

    async def _long_video(self, job, spec, q, prompt, extra, units):
        """20/30/60 s = 2/3/6 chained 10 s segments: the last frame of a segment starts the next one, ffmpeg joins the result.
        Every finished segment is a file on disk plus a row in generation_jobs.progress (cost, provider request id): after a restart
        the chain continues with the next segment, never repeating a finished one. A definite failure after >=1 finished segment
        delivers the finished part and charges only for it; an unknown outcome or a failed ffmpeg join is kept and retried later."""
        progress = [dict(p) for p in (job.get("progress") or []) if isinstance(p, dict)]
        segments = sorted((p for p in progress if p.get("key")), key=lambda p: p["i"])
        valid = []
        for number, item in enumerate(segments):
            path = self.storage.path(item["key"])
            if item["i"] != number or not path or not os.path.isfile(path):
                break
            valid.append(item)
        stopped = next((p["stopped"] for p in progress if "stopped" in p), None)
        degrade = bool(job.get("_degrade"))
        target = len(valid) if degrade and valid else min(units, stopped or units)
        progress = valid + [p for p in progress if "stopped" in p or (not p.get("key") and p.get("i") == len(valid))]
        error = None

        async def save():
            await self.db.save_progress(job["id"], progress)

        for index in range(len(valid), target):
            pending = next((p for p in progress if p.get("i") == index and not p.get("key")), None)

            async def remember(request_id, index=index):
                progress[:] = [p for p in progress if p.get("i") != index or p.get("key")] + [{"i": index, "request_id": request_id}]
                await save()
                await self.db.set_provider_task(job["id"], request_id)
            try:
                if index:
                    extra = {"first_frame": await video_stitch.last_frame_file(self.storage.path(valid[-1]["key"]))}
                out = await asyncio.wait_for(self._call(self.backend.video, q.model, prompt, spec.duration, spec.resolution,
                                                        on_request=remember, resume=(pending or {}).get("request_id"), **extra),
                                             JOB_TIMEOUTS["video"])
                reported = getattr(out, "api_usd", None)
                key = self.storage.save(out.data, "video/mp4")  # straight to disk: the bytes are released before the next segment
                del out
                info = await self._check_segment(key)
                entry = {"i": index, "key": key, "usd": float(reported or q.api_usd), "est": not reported,
                         "seconds": round(info["duration"], 2), "audio": info["audio"],
                         "request_id": (pending or {}).get("request_id")}
                valid.append(entry)
                progress[:] = [p for p in progress if p.get("i") != index] + [entry]
                await save()
            except (UnknownOutcome, asyncio.TimeoutError, asyncio.CancelledError):
                raise  # unknown outcome: reconciliation; finished segments stay on disk and in PostgreSQL
            except Exception as caught:  # a definite failure of a segment (or its frame extraction)
                error = caught
                log.warning("long video stopped at segment %s of %s: %s", index + 1, units, type(caught).__name__)
                break
        if not valid:
            raise error if isinstance(error, AIError) else AIError("video failed")
        done = len(valid)
        if error is not None and not any("stopped" in p for p in progress):
            progress.append({"stopped": done})  # the chain is over: a restart must not generate the missing segments
            await save()
        usd = sum(p.get("usd") or 0 for p in valid)
        estimated = any(p.get("est") for p in valid)
        segments_keys = [p["key"] for p in valid]
        if done == 1:
            key, segments_keys = valid[0]["key"], []
        else:
            key, tmp = self.storage.new_target("video/mp4")
            try:
                await video_stitch.concat_files([self.storage.path(k) for k in segments_keys], tmp)
                self.storage.commit(key, tmp)
            except Exception:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                if not degrade:
                    log.warning("long video join failed; %s finished segments are kept for a retry without the AI", done)
                    raise StitchPending() from None
                log.warning("long video join still failing; delivering the first segment")
                key, done, segments_keys = valid[0]["key"], 1, [k for k in segments_keys[1:]]
        seconds = round(sum(p.get("seconds") or 0 for p in valid[:done]), 2)
        stored = {"files": [{"key": key, "mime": "video/mp4", "name": "video.mp4"}], "final": self._cap(job, q.credits * done), "seconds": seconds}
        return {"stored": stored, "usd": usd, "estimated": estimated, "model": q.model, "segments": segments_keys}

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
            charged = await self.db.finalize_job_success(job, stored["final"], label, paid_only=paid_only)
            if job["action"] == "text_request" and stored.get("text"):
                try:
                    await self.db.save_exchange(job["user_id"], job["prompt"], stored["text"], kind="ai", model_slot=job["model_slot"])
                except Exception:
                    log.warning("web chat context was not saved")
            return charged is not None
        except Exception:
            log.exception("web job settlement failed; reconciliation")
            await self.db.mark_reconciliation(job["id"], "settlement pending")
            return False
