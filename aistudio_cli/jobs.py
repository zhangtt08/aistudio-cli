"""Local, atomic request journal. The submit boundary is durable before the UI click."""

from __future__ import annotations

import hashlib
import json
import msvcrt
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path


class Fault(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


ROOT = (
    Path(
        os.getenv("AISTUDIO_CLI_HOME")
        or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "aistudio-cli"
    )
    .expanduser()
    .resolve()
)
STORE = ROOT / "jobs"
OUT = ROOT / "outputs"
ALLOWED = {
    "360p": (640, 360),
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "4k": (3840, 2160),
}


def ident(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def exclusive():
    STORE.mkdir(parents=True, exist_ok=True)
    with (STORE / "profile.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Fault(
                "busy", "Another AI Studio command is active. Wait for it."
            ) from None
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def receipt(key):
    if not re.fullmatch("[a-f0-9]{24}", key):
        raise Fault("bad_id", "Invalid job ID.")
    return STORE / (key + ".json")


def load(key):
    f = receipt(key)
    if not f.exists():
        return None
    job = json.loads(f.read_text(encoding="utf8"))
    if job["id"] != key:
        raise Fault("invalid_journal", "Check job receipt.")
    return job


def record(job, **fields):
    job.update(fields, updated=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    path = receipt(job["id"])
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf8") as f:
        json.dump(job, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def ensure_tools():
    for cmd in ["ffprobe", "ffmpeg"]:
        if not shutil.which(cmd):
            raise Fault("missing_tool", cmd + " missing on PATH.")


def validate(path, req):
    ensure_tools()
    proc = subprocess.run(
        [
            "ffprobe",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            "mov",
            "-v",
            "error",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=40,
    )
    if proc.returncode:
        raise Fault("invalid_mp4", "ffprobe could not read the download.")
    streams = json.loads(proc.stdout)["streams"]
    v = next((s for s in streams if s["codec_type"] == "video"), None)
    if not v:
        raise Fault("missing_video", "No video stream.")
    size = (v["width"], v["height"])
    expected = ALLOWED[req["resolution"]]
    if req["aspect"] == "9:16":
        expected = expected[::-1]
    a = next((s for s in streams if s["codec_type"] == "audio"), {})
    duration = float(v.get("duration", 0))
    from fractions import Fraction

    fps = float(Fraction(v.get("avg_frame_rate", "0/1")))
    if (
        abs(duration - req["duration"]) > 0.15
        or abs(fps - 24) > 0.05
        or (req["aspect"] != "Auto" and size != expected)
        or (req["aspect"] == "Auto" and min(size) != min(expected))
    ):
        raise Fault(
            "media_mismatch",
            f"Got {size}, {duration}s, {fps}fps. Original kept for review.",
        )
    if a and abs(float(a.get("duration", duration)) - duration) > 0.10:
        raise Fault("av_drift", "Audio/video duration mismatch above 100 ms.")
    full = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            "mov",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(path),
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        timeout=160,
    )
    if full.returncode:
        raise Fault("corrupt_file", "Full decode failed.")
    return dict(
        width=size[0],
        height=size[1],
        seconds=duration,
        fps=fps,
        codec=v["codec_name"],
        audio=a.get("codec_name"),
        bytes=path.stat().st_size,
        sha256=fingerprint(path),
    )
