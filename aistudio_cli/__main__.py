"""Edge AI Studio. One request at a time, journal before Run, never retry Run."""

import argparse
import json
import math
import mimetypes
import os
import re
import subprocess
import sys
import time
from contextlib import nullcontext
from pathlib import Path

from . import __version__
from . import jobs as j
from .bridge import CHUNK, call
from .jobs import Fault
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
    view = {
        k: job[k]
        for k in ("id", "state", "updated", "error", "run_clicked", "collection_errors")
        if k in job
    }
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
        description="Microsoft Edge / Google AI Studio. Temporary background tab. JSON output.",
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
    b = sub.add_parser(
        "batch", help="Plan an image array locally. Pass --execute to run serially."
    )
    b.add_argument("manifest", type=Path)
    b.add_argument("--execute", action="store_true")
    b.add_argument("--timeout", type=int, default=420)
    b.add_argument("--connect", type=int, default=42)
    b.add_argument(
        "--max-new", type=int, help="Maximum number of fresh submissions in this batch"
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
            # Retain the legacy encoder for byte-exact recovery of old receipts.
            img.save(temp, "PNG", compress_level=settings.get("_png_level", 1))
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


def batch(a):
    """Validate the entire image list before any network I/O. Fail closed."""
    path = a.manifest.resolve(strict=True)
    if not path.is_file() or path.stat().st_size > 4194304:
        raise Fault("invalid_batch", "Use a UTF-8 JSON array up to 4 MiB.")
    try:
        rows = json.loads(path.read_text("utf-8-sig"))
    except (ValueError, UnicodeError) as exc:
        raise Fault("invalid_batch", "Invalid UTF-8 JSON.") from exc
    if not isinstance(rows, list) or not rows:
        raise Fault("invalid_batch", "Expected a non-empty JSON array.")
    allowed = {
        "prompt",
        "prompt_file",
        "refs",
        "aspect",
        "model",
        "resolution",
        "out_file",
        "take",
    }
    plan, keys, outputs = [], set(), set()
    base = parser().parse_args(["image", "--prompt", "placeholder"])
    started = time.monotonic()
    with j.exclusive():
        for n, row in enumerate(rows, 1):
            bad = Fault("invalid_batch", f"Check fields in image row {n}.")
            if (
                not isinstance(row, dict)
                or row.keys() - allowed
                or ("prompt" in row) == ("prompt_file" in row)
            ):
                raise bad
            if any(
                not isinstance(v, str) or not v.strip()
                for k, v in row.items()
                if k not in {"take", "refs"}
            ):
                raise bad
            refs = row.get("refs", [])
            if not isinstance(refs, list) or any(
                not isinstance(x, str) or not x for x in refs
            ):
                raise bad
            if type(row.get("take", 1)) is not int:
                raise bad
            args = argparse.Namespace(**vars(base))
            args.prompt = row.get("prompt")
            args.prompt_file = (
                path.parent / row["prompt_file"] if "prompt_file" in row else None
            )
            args.files = [path.parent / x for x in refs]
            args.out_file = Path(row["out_file"]) if "out_file" in row else None
            args.timeout = a.timeout
            args.connect = a.connect
            for k in ("take", "aspect", "resolution", "model"):
                if k in row:
                    setattr(args, k, row[k])
            spec, _, draft = prepare(args)
            if any(not item["mime"].startswith("image/") for item in spec["files"]):
                raise bad
            key = draft["id"]
            old = j.load(key)
            output = destination(Path((old or draft)["output"]), "image", key)
            if key in keys or output in outputs:
                raise Fault(
                    "duplicate_row",
                    f"Row {n} repeats a request or file. Use distinct takes and paths.",
                )
            keys.add(key)
            outputs.add(output)
            if output.exists():
                if not old or old.get("media", {}).get("sha256") != j.fingerprint(
                    output
                ):
                    raise Fault("output_conflict", f"Conflicting file in row {n}.")
                action = "reuse"
            else:
                action = "resume" if old else "new"
            plan.append((args, dict(row=n, id=key, action=action)))
        if not 2 <= a.connect <= 180:
            raise Fault("bad_connect", "Use 2..180.")
        new_count = sum(view["action"] == "new" for _, view in plan)
        if not a.execute:
            return dict(submitted=False, new_count=new_count, rows=[v for _, v in plan])
        if a.max_new is not None and new_count > a.max_new:
            raise Fault("batch_limit", "More new jobs than --max-new. Check the plan.")
        completed = []
        for args, view in plan:
            key = view["id"]
            print(
                f"row={view['row']} job={key} phase={view['action']}",
                file=sys.stderr,
                flush=True,
            )
            if view["action"] == "resume":
                args = argparse.Namespace(
                    op="resume", id=key, timeout=a.timeout, connect=a.connect
                )
            r = run(args, locked=True, expected=key)
            if r.get("cleanup") == "pending":
                err = Fault(
                    "cleanup_pending", "Result saved. Resume this ID to finish cleanup."
                )
                err.job_id = key
                raise err
            output = str(Path(r["job"]["output"]).relative_to(OUTPUT))
            completed.append(
                {
                    **view,
                    "output": output,
                    "submitted": r["submitted"],
                    "cleanup": r["cleanup"],
                    "elapsed_s": r["elapsed_s"],
                }
            )
        return dict(
            rows=completed,
            new_count=new_count,
            submitted=any(x["submitted"] for x in completed),
            elapsed_s=round(time.monotonic() - started, 3),
        )


# A recovery attempt may only read the same tab or saved conversation.
# Never replay a prompt, upload or Run, even after a disconnected bridge.
IMAGE_READ_ERRORS = {
    "foreground_required_render",
    "minimize_workspace",
    "timeout",
    "page_stalled",
    "media_fetch_failed",
    "generation_failed",
    "empty_result",
    "missing_result",
    "short_result",
}
FINAL_ERRORS = {"blocked_by_model", "quota", "permission_denied"}


def collect_result(exchange, spec, files, part, save, job):
    key = job["id"]
    image = spec["mode"] == "image"
    # An explicit resume keeps its own timeout. Fresh jobs get bounded
    # read-only recovery: one usual collection and one late result check.
    retries = 2 if image and not spec.get("resume") else 0
    refreshed = False
    request = spec
    for attempt in range(retries + 1):
        try:
            result = exchange(request, [] if attempt else files, part, save)
            if image and (
                not part.is_file()
                or not part.stat().st_size
                or result.get("bytes") != part.stat().st_size
            ):
                raise Fault("short_result", "Incomplete image transfer.")
            return result
        except Fault as failure:
            if (
                attempt >= retries
                or job["state"] not in ("submitting", "waiting")
                or failure.code not in IMAGE_READ_ERRORS
            ):
                raise
            # A persistent error is not a reason to keep retrying the UI.
            if attempt and failure.code == "generation_failed":
                raise
            if part.exists():
                if part.is_symlink():
                    raise Fault("unsafe_output", "Refusing linked partial.")
                part.rename(
                    part.with_name(part.name + ".interrupted-" + str(time.time_ns()))
                )
            history = job.setdefault("collection_errors", [])
            history.append(failure.code)
            j.record(job, collection_errors=history[-2:])
            print(
                f"job={key} phase=collecting attempt={attempt + 1} reason={failure.code}",
                file=sys.stderr,
                flush=True,
            )
            request = dict(
                id=key,
                mode="image",
                model=spec["model"],
                resume=True,
                reuse=True,
                timeout=120 if not attempt else 100,
                settings=job["request"]["settings"],
            )
            if job.get("url"):
                request["url"] = job["url"]
            # Refresh at most once. Never navigate an unsaved tab, never
            # refresh for a generic alert or while the page reports Stop.
            if (
                not refreshed
                and request.get("url")
                and failure.code
                in {"timeout", "foreground_required_render", "media_fetch_failed"}
            ):
                refreshed = True
                try:
                    ready = exchange(
                        dict(request, reloadSaved=True, timeout=15), [], part, save
                    )
                except Fault as refresh:
                    if refresh.code not in (
                        "saved_view_reloading",
                        "still_generating",
                        "timeout",
                    ):
                        raise
                    time.sleep(1.4)
                else:
                    # The image can finish between the timeout and refresh check.
                    if (
                        not part.is_file()
                        or not part.stat().st_size
                        or ready.get("bytes") != part.stat().st_size
                    ):
                        raise Fault("short_result", "Incomplete recovery transfer.")
                    return ready
            elif attempt:
                time.sleep(1)
    raise AssertionError("unreachable")


def run(a, *, locked=False, expected=None):
    if a.op == "batch":
        return batch(a)
    if a.op == "setup":
        with j.exclusive():
            return setup(a.rotate)
    if a.op == "help":
        return {
            "commands": [
                "doctor",
                "models",
                "inspect",
                "batch",
                "status",
                "resume",
                "release",
                *MODELS,
            ],
            "note": "Use <command> --help. models and inspect query the signed-in website.",
        }

    started = time.monotonic()

    def exchange(job, files=None, part=None, journal=None):
        if part is not None:
            job = dict(job, verifyLocal=True)
        return call(job, files or [], part, journal, connect=a.connect)

    def finish_local(job, reused, submitted):
        cleanup = None
        if job.get("awaiting_verification"):
            try:
                ack = call(
                    dict(mode="verified", id=job["id"]), [], None, None, connect=8
                )
                cleanup = ack["cleanup"]
                j.record(job, awaiting_verification=False)
            except (Fault, OSError, KeyError):
                # The file is already durable. Retrying resume can only acknowledge it.
                cleanup = "pending"
        return dict(
            job=job,
            reused=reused,
            submitted=submitted,
            cleanup=cleanup,
            elapsed_s=round(time.monotonic() - started, 3),
        )

    if not 2 <= a.connect <= 180:
        raise Fault("bad_connect", "Use 2..180.")
    if a.op in ("status", "resume", "release"):
        old = j.load(a.id)
        if not old:
            raise Fault("unknown_job", "Check ID.")
        if a.op == "status":
            return dict(job=old, exists=Path(old["output"]).is_file())
    with nullcontext() if locked else j.exclusive():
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
        if expected is not None and key != expected:
            raise Fault("input_changed", "Batch input changed after preflight.")
        out = destination(Path(job["output"]), mode, key)
        part = out.with_name("." + key + ".partial")
        if part.is_symlink():
            raise Fault("unsafe_output", "Refusing symlink.")
        if out.exists():
            if job.get("media", {}).get("sha256") != j.fingerprint(out):
                raise Fault("output_conflict", "Choose another output. No overwrite.")
            if job["state"] != "complete":
                j.record(job, state="complete", error=None)
            return finish_local(job, reused=True, submitted=False)
        if a.op == "resume" and mode in ("image", "tts", "music"):
            stage = out.with_name("." + part.stem + ".verified" + out.suffix)
            if stage.is_symlink():
                raise Fault("unsafe_output", "Refusing linked staging file.")
            if stage.is_file() and job["state"] in ("verified", "received"):
                # A crash between the verified journal write and final rename
                # should cost neither another download nor another conversion.
                if job["state"] == "verified" and j.fingerprint(stage) == job.get(
                    "media", {}
                ).get("sha256"):
                    stage.rename(out)
                    j.record(job, state="complete", error=None)
                    if part.is_file() and not part.is_symlink():
                        part.unlink()
                    return finish_local(job, reused=True, submitted=False)
                # Preserve unexpected bytes. Rebuild only from the original transfer.
                stage.rename(
                    stage.with_name(stage.name + ".interrupted-" + str(time.time_ns()))
                )
        if a.op != "resume" and job["state"] != "new":
            raise Fault(
                "already_submitted",
                "Use resume " + key + ". Never resubmit automatically.",
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        if mode in ("tts", "music", "video"):
            j.ensure_tools()

        def save(state, data):
            if data.get("phase") == "run_clicked":
                job["run_clicked"] = True
            url = data.get("url")
            if url and re.fullmatch(
                r"https://aistudio\.google\.com/(prompts|music)/[\w-]{10,160}", url
            ):
                if mode == "image" and job.get("url") and job["url"] != url:
                    raise Fault(
                        "wrong_conversation",
                        "Image conversation changed. Check the original tab.",
                    )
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
                result = collect_result(exchange, spec, files, part, save, job)
                if "text" in result:
                    with part.open("x", encoding="utf8", newline="") as f:
                        f.write(result["text"])
                if not part.exists() or part.stat().st_size != result.get(
                    "bytes", part.stat().st_size
                ):
                    raise Fault("short_result", "Incomplete download.")
                if result.get("awaitingVerification"):
                    job["awaiting_verification"] = True
                job["received"] = part.stat().st_size
                save("received", result)
            settings = spec["settings"]
            if mode == "image":
                prior = job.get("media")
                level = prior.get("png_level", 6) if prior else 1
                settings = dict(settings, _png_level=level)
            src, media = convert(part, out, mode, settings)
            if mode == "image":
                media["png_level"] = level
            if job.get("media") and job["media"]["sha256"] != media["sha256"]:
                raise Fault("recovery_mismatch", "Recovered media differs.")
            j.record(job, state="verified", media=media)
            src.rename(out)
            if src != part:
                part.unlink()
            j.record(job, state="complete", error=None)
            return finish_local(job, submitted=a.op != "resume", reused=False)
        except Exception as e:
            if (
                getattr(e, "code", None) in ("placeholder_audio", "audio_decode")
                and part.is_file()
            ):
                job.pop("received", None)
                j.record(job, state="waiting")
            if job["state"] == "received" and job.get("awaiting_verification"):
                # A corrupt payload must not trap resume in the same local decode.
                job.pop("received", None)
                job["state"] = "waiting"
                stage = out.with_name("." + part.stem + ".verified" + out.suffix)
                if (
                    stage.is_file()
                    and not stage.is_symlink()
                    and getattr(e, "code", "") != "stale_stage"
                ):
                    stage.rename(
                        stage.with_name(stage.name + ".invalid-" + str(time.time_ns()))
                    )
            if job["state"] != "new":
                j.record(job, error=getattr(e, "code", type(e).__name__))
                e.job_id = key
                e.has_saved_url = bool(job.get("url"))
                e.run_clicked = job.get("run_clicked")
                e.phase = job["state"]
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
            recovery="resume " + key
            if key and code not in FINAL_ERRORS | {"no_saved_tab", "wrong_conversation"}
            else None,
            phase=getattr(exc, "phase", None),
            has_saved_url=getattr(exc, "has_saved_url", None),
            run_clicked=getattr(exc, "run_clicked", None),
        )
        if os.environ.get("AISTUDIO_CLI_DEBUG") == "1":
            raise
        return 4 if code == "busy" else 3


if __name__ == "__main__":
    sys.exit(main())
