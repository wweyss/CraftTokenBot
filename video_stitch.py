"""ffmpeg helpers for long videos: last frame of a segment (-> start frame of the next one) and lossless concatenation.

Every ffmpeg call runs under one global semaphore (memory protection) and a hard timeout; temp files live in a private
temporary directory that is always removed. Nothing here talks to a paid API.
"""
import asyncio
import os
import shutil
import tempfile

FFMPEG_SLOTS = 4
FFMPEG_TIMEOUT = 120
_sem = asyncio.Semaphore(FFMPEG_SLOTS)  # global: at most 4 ffmpeg processes at once


class StitchError(Exception):
    pass


def available() -> bool:
    return shutil.which("ffmpeg") is not None


async def _ffmpeg(*args):
    async with _sem:
        try:
            proc = await asyncio.create_subprocess_exec("ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *args,
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        except OSError as error:
            raise StitchError("ffmpeg is not installed") from error
        try:
            _, err = await asyncio.wait_for(proc.communicate(), FFMPEG_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise StitchError("ffmpeg timeout") from None
        except asyncio.CancelledError:
            proc.kill()
            raise
    if proc.returncode != 0:
        raise StitchError((err or b"").decode("utf-8", "replace")[-200:] or "ffmpeg failed")


async def last_frame(video: bytes) -> tuple[bytes, str]:
    """(PNG bytes, mime) of the final frame of an MP4."""
    work = tempfile.mkdtemp(prefix="gs-frame-")
    try:
        src, dst = os.path.join(work, "in.mp4"), os.path.join(work, "last.png")
        await asyncio.to_thread(_write, src, video)
        await _ffmpeg("-y", "-sseof", "-0.1", "-i", src, "-vframes", "1", dst)
        data = await asyncio.to_thread(_read, dst)
        if not data:
            raise StitchError("empty frame")
        return data, "image/png"
    finally:
        shutil.rmtree(work, ignore_errors=True)


async def concat(parts: list[bytes]) -> bytes:
    """Join MP4 segments (same codec/size from the same model) with the concat demuxer: `-c copy`, re-encode only as a fallback."""
    if len(parts) == 1:
        return parts[0]
    work = tempfile.mkdtemp(prefix="gs-concat-")
    try:
        names = []
        for i, data in enumerate(parts):
            name = os.path.join(work, f"seg{i}.mp4")
            await asyncio.to_thread(_write, name, data)
            names.append(name)
        lst, out = os.path.join(work, "list.txt"), os.path.join(work, "out.mp4")
        await asyncio.to_thread(_write, lst, "".join(f"file '{n.replace(chr(92), '/')}'\n" for n in names).encode())
        try:
            await _ffmpeg("-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out)
        except StitchError:
            await _ffmpeg("-y", "-f", "concat", "-safe", "0", "-i", lst, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", out)
        data = await asyncio.to_thread(_read, out)
        if not data:
            raise StitchError("empty output")
        return data
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _write(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()
