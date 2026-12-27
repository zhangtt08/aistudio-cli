"""Edge AI Studio. One request at a time, journal before Run, never retry Run."""

import argparse
import json
import math
import mimetypes
import os
import re
import subprocess
import sys
from pathlib import Path

from . import jobs as j, __version__
from .jobs import Fault
from .bridge import CHUNK, call
from .pair import setup


def report(ok, **fields):
    print(json.dumps({"ok": ok, **fields}, ensure_ascii=False))


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        report(
            False,
            error="invalid_args",
            hint="Use aistudio <command> --help to check options.",
            submitted=False,
        )
        self.exit(2)


def public_result(result):
    if "job" not in result:
        return result
    job = result["job"]
    view = {k: job[k] for k in ("id", "state", "updated", "error") if k in job}
    view.update(
        model=job["request"]["model"],
        mode=job["request"]["mode"],
        output=str(Path(job["output"]).relative_to(OUTPUT)),
    )
    if "media" in job:
        view["media"] = {k: v for k, v in job["media"].items() if k != "sha256"}
    return {**result, "job": view}


MODELS = {
    "chat": "gemini-4-hydrogen",
    "image": "gemini-nano-banana-3",
    "video": "gemini-omni-1.2-flash",
    "music": "lyria-4",
    "tts": "gemini-3.8-flash-tts",
    "transcribe": "gemini-transcribe-1",
    "decision": "gemini-decision-2",
    "agent": "deep-research-preview-04-2026",
    "live": "gemini-live-duplex-1",
    "build": "gemini-4-hydrogen",
}
EXT = {
    "chat": ".txt",
    "image": ".png",
    "music": ".wav",
    "tts": ".wav",
    "video": ".mp4",
    "transcribe": ".txt",
    "decision": ".txt",
    "agent": ".txt",
    "build": ".txt",
    "live": ".txt",
}
SETTINGS = "duration resolution aspect task thinking media_resolution format background temperature top_p max_tokens system search image_search code url_context structured timestamps speakers smart vocabulary language voice style".split()
OUTPUT = j.OUT


def parser():
    p = CommandParser(
        prog="aistudio",
        description="Microsoft Edge / Google AI Studio. Single minimized workspace. JSON output.",
    )
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(required=True, dest="op")
    init = sub.add_parser(
        "setup", help="Create or refresh the private Edge extension directory"
    )
    init.add_argument(
        "--rotate",
        action="store_true",
        help="Replace the local pairing key and reload the extension manually",
    )
    for name in [
        "doctor",
        "models",
        "inspect",
        "status",
        "resume",
        "release",
        "help",
    ] + list(MODELS):
        q = sub.add_parser(name)
        q.add_argument("--json", action="store_true")
        q.add_argument(
            "--connect", type=int, default=42, help="Wait for Edge extension (seconds)"
        )
        if name in ("status", "resume", "release"):
            q.add_argument("id")
            if name == "resume":
                q.add_argument("--timeout", type=int, default=60)
            if name == "release":
                q.add_argument(
                    "--confirm",
                    action="store_true",
                    required=True,
                    help="Allow a new job to replace a pending workspace",
                )
        if name == "inspect":
            q.add_argument("section", choices=MODELS)
            q.add_argument("--model")
        if name not in MODELS:
            continue
        q.add_argument("--model", default=MODELS[name])
        q.add_argument(
            "--dry-run",
            action="store_true",
            help="Verify controls. Selected inputs are uploaded; no Run.",
        )
        q.add_argument("--timeout", type=int, default=420)
        q.add_argument("--out-file", type=Path)
        q.add_argument("--take", type=int, default=1)
        m = q.add_mutually_exclusive_group(
            required=name not in ("transcribe", "live", "build")
        )
        m.add_argument("--prompt", "--text")
        m.add_argument("--prompt-file", type=Path)
        if name in ("chat", "agent", "transcribe", "image", "video", "music"):
            q.add_argument(
                "--file",
                "--image",
                "--ref",
                "--initial-frame",
                "--audio",
                "--video",
                dest="files",
                type=Path,
                action="append",
                help="Repeat for multiple inputs, if the model permits.",
            )
        if name in ("chat", "agent", "image", "decision"):
            q.add_argument("--thinking")
            q.add_argument("--system")
            q.add_argument("--search", action=argparse.BooleanOptionalAction)
        if name in ("chat", "agent", "decision", "tts"):
            q.add_argument("--temperature", type=float)
        if name in ("chat", "agent", "decision"):
            q.add_argument("--max-tokens", type=int)
            q.add_argument("--top-p", type=float)
            q.add_argument("--media-resolution")
            for k in ("code", "url-context", "structured"):
                q.add_argument("--" + k, action=argparse.BooleanOptionalAction)
        if name == "video":
            q.add_argument("--aspect", choices=["Auto", "16:9", "9:16"], default="16:9")
            q.add_argument("--duration", type=int, choices=range(3, 16), default=3)
            q.add_argument("--resolution", choices=j.ALLOWED, default="720p")
            q.add_argument(
                "--task", choices=["text", "image", "reference", "edit", "extend"]
            )
        if name == "image":
            q.add_argument("--aspect", default="Auto")
            q.add_argument("--resolution", help="Exact website option such as 1K or 2K")
            q.add_argument("--background", choices=["Auto", "Opaque", "Transparent"])
            q.add_argument("--format", choices=["Images only", "Images & text"])
            q.add_argument("--image-search", action=argparse.BooleanOptionalAction)
        if name == "transcribe":
            q.add_argument("--language")
            q.add_argument("--vocabulary")
            for k in ("timestamps", "speakers", "smart"):
                q.add_argument("--" + k, action=argparse.BooleanOptionalAction)
        if name == "tts":
            q.add_argument("--voice")
            q.add_argument("--style")
    return p


def model_id(model):
    model = {"omni-1.2-flash": MODELS["video"]}.get(model, model)
    if not re.fullmatch("[a-z0-9][a-z0-9.-]{1,79}", model):
        raise Fault("invalid_model", "Use an exact model ID from models.")
    return model


def destination(path, mode, key):
    path = OUTPUT / (path or (mode + "-" + key + EXT[mode]))
    out = path.resolve()
    root = OUTPUT.resolve()
    if (
        path.is_symlink()
        or not out.is_relative_to(root)
        or out == root
        or any(
            re.search(r'[<>:"|?*]|[ .]$', p)
            or p.split(".")[0].upper()
            in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
            or re.fullmatch(r"(COM|LPT)[1-9¹²³]", p.split(".")[0], re.I)
            for p in out.relative_to(root).parts
        )
    ):
        raise Fault(
            "unsafe_output", "Use a relative file name inside the outputs folder."
        )
    if out.suffix.lower() != EXT[mode]:
        raise Fault("wrong_extension", "Use " + EXT[mode])
    return out


def prepare(a):
    mode = a.op
    model = model_id(a.model)
    prompt = (
        (
            a.prompt_file.read_text(encoding="utf-8-sig")
            if a.prompt_file
            else a.prompt or ""
        )
        .strip()
        .replace("\r\n", "\n")
    )
    if (
        (not prompt and mode not in ("transcribe", "build", "live"))
        or len(prompt) > 100000
        or "\0" in prompt
    ):
        raise Fault("invalid_prompt", "Check prompt length.")
    if a.take < 1 or not 15 <= a.timeout <= 3600:
        raise Fault("invalid_option", "Use --take >=1 and --timeout 15..3600.")
    files = [x.resolve(strict=True) for x in getattr(a, "files", None) or []]
    meta = []
    digests = []
    if len(files) > 12:
        raise Fault("too_many_files", "At most 12 inputs per request.")
    for i, path in enumerate(files):
        mime = mimetypes.guess_type(path.name)[0] or ""
        if (
            not path.is_file()
            or not 0 < path.stat().st_size <= 128 * 1024**2
            or not (
                mime.startswith(("audio/", "image/", "video/", "text/"))
                or mime in ("application/pdf", "application/json")
            )
        ):
            raise Fault(
                "invalid_attachment",
                "Use audio, image, video, text, JSON or PDF up to 128 MiB.",
            )
        if mode in ("music", "transcribe") and not mime.startswith("audio/"):
            raise Fault("audio_required", "Use a local audio file.")
        meta.append(
            dict(
                index=i,
                name=f"input-{i + 1}{path.suffix.lower()}",
                mime=mime,
                parts=math.ceil(path.stat().st_size / CHUNK),
            )
        )
        digests.append(j.fingerprint(path))
    if mode == "transcribe" and len(files) != 1:
        raise Fault("audio_required", "Pass --audio FILE.")
    settings = {k: v for k in SETTINGS if (v := getattr(a, k, None)) is not None}
    for k, lo, hi in [("temperature", 0, 2), ("top_p", 0, 1), ("max_tokens", 1, 65536)]:
        if k in settings and not lo <= settings[k] <= hi:
            raise Fault("bad_setting", k)
    if mode == "video":
        t = a.task or (
            "text" if not files else "image" if len(files) == 1 else "reference"
        )
        rules = {
            "text": (0, 0, ""),
            "image": (1, 1, "image/"),
            "reference": (1, 12, "image/"),
            "edit": (1, 1, "video/"),
            "extend": (1, 1, "video/"),
        }
        lo, hi, typ = rules[t]
        if not lo <= len(files) <= hi or any(
            not m["mime"].startswith(typ) for m in meta
        ):
            raise Fault("wrong_inputs", "Check --task and attachments.")
        settings["task"] = {
            "text": "Text to Video",
            "image": "Image to Video",
            "reference": "Reference to Video",
            "edit": "Edit Video",
            "extend": "Extend Video",
        }[t]
    public = {
        k: v for k, v in settings.items() if k not in ("system", "style", "vocabulary")
    }
    req = dict(
        mode=mode,
        model=model,
        take=a.take,
        settings=public,
        prompt_sha256=j.ident(prompt.encode()),
        input_sha256=digests,
        options_sha256=j.ident(json.dumps(settings, sort_keys=True).encode()),
    )
    key = j.ident(json.dumps(req, sort_keys=True).encode())[:24]
    out = destination(a.out_file, mode, key)
    spec = dict(
        id=key,
        mode=mode,
        model=model,
        settings=settings,
        prompt=prompt,
        files=meta,
        dry=a.dry_run,
        timeout=a.timeout,
    )
    return (
        spec,
        files,
        dict(id=key, output=str(out), request=req, state="new", route="edge-extension"),
    )


def convert(source, out, mode, settings):
    temp = out.with_name("." + source.stem + ".verified" + out.suffix)
    if temp.exists() or temp.is_symlink():
        raise Fault("stale_stage", "Inspect prior staging file.")
    if mode == "video":
        media = j.validate(source, settings)
    elif mode == "image":
        from PIL import Image

        with Image.open(source) as img:
            img.load()
            if img.width < 128 or img.height < 128:
                raise Fault("invalid_image", "Image too small.")
            img.save(temp, "PNG")
            media = dict(width=img.width, height=img.height, source_format=img.format)
    elif mode in ("music", "tts"):
        proc = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-xerror",
                "-nostdin",
                "-n",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-c:a",
                "pcm_s16le",
                str(temp),
            ],
            capture_output=True,
            timeout=150,
        )
        if proc.returncode:
            raise Fault("audio_decode", "Cannot decode generated audio.")
        import wave

        with wave.open(str(temp), "rb") as f:
            media = dict(
                seconds=f.getnframes() / f.getframerate(),
                rate=f.getframerate(),
                channels=f.getnchannels(),
            )
        if media["seconds"] < 0.15:
            temp.unlink()
            raise Fault(
                "placeholder_audio",
                "Audio is a player placeholder. Keep the original tab and resume.",
            )
    else:
        if not source.stat().st_size:
            raise Fault("empty_text", "Empty text.")
        media = dict(characters=len(source.read_text("utf8")))
    src = temp if mode in ("music", "tts", "image") else source
    media.update(sha256=j.fingerprint(src), bytes=src.stat().st_size)
    return src, media


def run(a):
    if a.op == "setup":
        with j.exclusive():
            return setup(a.rotate)
    if a.op == "help":
        return {
            "commands": list(MODELS),
            "note": "Use <command> --help. models and inspect query the signed-in website.",
        }

    def exchange(job, files=None, part=None, journal=None):
        return call(job, files or [], part, journal, connect=a.connect)

    if not 2 <= a.connect <= 180:
        raise Fault("bad_connect", "Use 2..180.")
    if a.op in ("status", "resume", "release"):
        old = j.load(a.id)
        if not old:
            raise Fault("unknown_job", "Check ID.")
        if a.op == "status":
            return dict(job=old, exists=Path(old["output"]).is_file())
    with j.exclusive():
        if a.op == "doctor":
            return exchange({"mode": "doctor"})
        if a.op == "models":
            return exchange(dict(mode="models", model=MODELS["chat"], id="catalog"))
        if a.op == "inspect":
            return exchange(
                dict(
                    mode=a.section,
                    model=model_id(a.model or MODELS[a.section]),
                    id="inspect",
                    inspect=True,
                )
            )
        if a.op == "release":
            result = exchange(dict(mode="release", id=a.id))
            return result
        if a.op == "resume":
            if not 10 <= a.timeout <= 3600:
                raise Fault("bad_timeout", "Use 10..3600 seconds.")
            job = j.load(a.id)
            r = job["request"]
            mode = r.get("mode", "video")
            s = r.get("settings", r)
            spec = dict(
                id=a.id,
                mode=mode,
                model=r["model"],
                timeout=a.timeout,
                resume=True,
                settings=s,
            )
            if job.get("url"):
                spec.update(url=job["url"])
            else:
                spec.update(reuse=True)
            files = []
        else:
            spec, files, job = prepare(a)
            mode = a.op
            if spec["dry"]:
                exchange(spec, files)
                return dict(
                    submitted=False,
                    model=spec["model"],
                    settings=job["request"]["settings"],
                )
            job = j.load(job["id"]) or job
        key = job["id"]
        out = destination(Path(job["output"]), mode, key)
        part = out.with_name("." + key + ".partial")
        if part.is_symlink():
            raise Fault("unsafe_output", "Refusing symlink.")
        if out.exists():
            if job.get("media", {}).get("sha256") != j.fingerprint(out):
                raise Fault("output_conflict", "Choose another output. No overwrite.")
            if job["state"] != "complete":
                j.record(job, state="complete", error=None)
            return dict(job=job, reused=True, submitted=False)
        if a.op != "resume" and job["state"] != "new":
            raise Fault(
                "already_submitted",
                "Use resume " + key + ". Never resubmit automatically.",
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        if mode in ("tts", "music", "video"):
            j.ensure_tools()

        def save(state, data):
            url = data.get("url")
            if url and re.fullmatch(
                r"https://aistudio\.google\.com/(prompts|music)/[\w-]{10,160}", url
            ):
                job["url"] = url
            if state == "submitting":
                if any(
                    j.fingerprint(p) != h
                    for p, h in zip(files, job["request"]["input_sha256"])
                ):
                    raise Fault("input_changed", "Input changed before submission.")
                print("job=" + key + " phase=submitting", file=sys.stderr, flush=True)
            j.record(job, state=state)

        try:
            if not part.exists() or job.get("received") != part.stat().st_size:
                if part.exists():
                    if a.op != "resume":
                        raise Fault("file_pending", "Check partial output.")
                    part.rename(
                        part.with_name(
                            part.name + ".interrupted-" + str(os.stat(part).st_mtime_ns)
                        )
                    )
                result = exchange(spec, files, part, save)
                if "text" in result:
                    with part.open("x", encoding="utf8", newline="") as f:
                        f.write(result["text"])
                if not part.exists() or part.stat().st_size != result.get(
                    "bytes", part.stat().st_size
                ):
                    raise Fault("short_result", "Incomplete download.")
                job["received"] = part.stat().st_size
                save("received", result)
            src, media = convert(part, out, mode, spec["settings"])
            if job.get("media") and job["media"]["sha256"] != media["sha256"]:
                raise Fault("recovery_mismatch", "Recovered media differs.")
            j.record(job, state="verified", media=media)
            src.rename(out)
            if src != part:
                part.unlink()
            j.record(job, state="complete", error=None)
            return dict(job=job, submitted=a.op != "resume", reused=False)
        except Exception as e:
            if (
                getattr(e, "code", None) in ("placeholder_audio", "audio_decode")
                and part.is_file()
            ):
                job.pop("received", None)
                j.record(job, state="waiting")
            if job["state"] != "new":
                j.record(job, error=getattr(e, "code", type(e).__name__))
                e.job_id = key
            raise


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf8")
    a = parser().parse_args(argv)
    try:
        report(True, **public_result(run(a)))
        return 0
    except Exception as exc:
        key = getattr(exc, "job_id", None)
        code = getattr(exc, "code", type(exc).__name__)
        report(
            False,
            error=code,
            id=key,
            hint=str(exc) if isinstance(exc, Fault) else "Check files and job state.",
            recovery="resume " + key if key else None,
        )
        if os.environ.get("AISTUDIO_CLI_DEBUG") == "1":
            raise
        return 4 if code == "busy" else 3


if __name__ == "__main__":
    sys.exit(main())
