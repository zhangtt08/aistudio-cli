"""An ephemeral, loopback-only job rendezvous for the paired Edge extension."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from .jobs import Fault
from .pair import require_pair

PORT = 31947
CHUNK = 524288


def proof(secret, message):
    return hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()


def job_deadline(job):
    if job.get("dry") or job.get("inspect") or job["mode"] == "models":
        return 155 if job.get("files") else 80
    if job["mode"] in ("doctor", "release", "verified"):
        return 12
    return job.get("timeout", 60) + (
        145 if job.get("resume") else 300 if job.get("files") else 150
    )


def call(job, files, sink, journal, connect=42):
    pair = re.fullmatch(
        'const PAIR = "([a-f0-9]{64})";', require_pair().read_text("ascii").strip()
    )
    if not pair:
        raise Fault(
            "pair_missing", "Run aistudio setup --rotate and reload the extension."
        )
    secret = pair[1].encode()
    challenge = secrets.token_hex(18)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(4)

        def reply(self, obj=None, code=200):
            data = json.dumps(obj or {}, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def allowed(self):
            origin = self.headers.get("Origin", "")
            return self.headers.get("Host") == f"127.0.0.1:{PORT}" and (
                not origin or re.fullmatch(r"chrome-extension://[a-p]{32}", origin)
            )

        def do_GET(self):
            u = urlsplit(self.path)
            nonce = parse_qs(u.query).get("nonce", [""])[0]
            if (
                not self.allowed()
                or u.path != "/hello"
                or not re.fullmatch("[a-f0-9-]{36}", nonce)
                or self.server.token
            ):
                return self.reply(code=404)
            self.reply(
                dict(
                    id=challenge,
                    proof=proof(secret, "server:" + nonce + ":" + challenge),
                )
            )

        def do_POST(self):
            if not self.allowed():
                return self.reply(code=403)
            s = self.server
            token = self.headers.get("X-Studio-Session", "")
            if self.path == "/claim":
                nonce = self.headers.get("X-Studio-Nonce", "")
                if (
                    s.token
                    or not re.fullmatch("[a-f0-9-]{36}", nonce)
                    or not hmac.compare_digest(
                        token, proof(secret, "edge:" + nonce + ":" + challenge)
                    )
                ):
                    return self.reply(code=403)
                s.token = token
                s.until = time.monotonic() + job_deadline(job)
                return self.reply(job)
            if not s.token or not hmac.compare_digest(token, s.token):
                return self.reply(code=403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8_000_000:
                    return self.reply(code=413)
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    return self.reply(code=400)
                if self.path == "/input":
                    i, part = data["index"], data["part"]
                    if not (
                        0 <= i < len(files) and 0 <= part < job["files"][i]["parts"]
                    ):
                        return self.reply(code=400)
                    with files[i].open("rb") as f:
                        f.seek(part * CHUNK)
                        block = f.read(CHUNK)
                    return self.reply({"data": base64.b64encode(block).decode()})
                if self.path == "/commit":
                    if (
                        s.committed
                        or job.get("dry")
                        or job.get("inspect")
                        or job.get("resume")
                        or job["mode"] in ("doctor", "models", "release", "verified")
                    ):
                        return self.reply(code=409)
                    journal("submitting", {})
                    s.committed = True
                elif self.path == "/progress":
                    if not (s.committed or job.get("resume")):
                        return self.reply(code=409)
                    journal("waiting", data)
                elif self.path == "/chunk":
                    if (
                        not (s.committed or job.get("resume"))
                        or not sink
                        or data["pos"] != s.pos
                    ):
                        return self.reply(code=409)
                    buf = base64.b64decode(data["data"], validate=True)
                    if len(buf) > CHUNK or s.pos + len(buf) > 768 * 1024**2:
                        return self.reply(code=413)
                    with sink.open("xb" if not s.pos else "ab") as f:
                        f.write(buf)
                    s.pos += len(buf)
                elif self.path in ("/error", "/done"):
                    s.answer = data
                elif self.path != "/heartbeat":
                    return self.reply(code=404)
                self.reply()
            except (ConnectionError, TimeoutError):
                return
            except Fault as exc:
                s.answer = {"error": exc.code}
                self.reply(code=409)
            except Exception as exc:
                s.answer = {"error": "local_" + type(exc).__name__}
                self.reply(code=400)

    try:
        server = HTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as e:
        raise Fault("port_busy", "127.0.0.1:31947 already in use.") from e
    with server as s:
        s.timeout = 0.4
        s.token = None
        s.answer = None
        s.committed = False
        s.pos = 0
        s.until = time.monotonic() + connect
        while s.answer is None and time.monotonic() < s.until:
            s.handle_request()
        if s.answer is None:
            if s.token:
                raise Fault(
                    "bridge_timeout",
                    "The page stalled. Keep the workspace. Use resume for submitted jobs."
                    if s.committed or job.get("resume")
                    else "Page did not respond in time. No generation submitted.",
                )
            raise Fault(
                "extension_offline",
                "Load the local Edge extension or click its icon. No request submitted.",
            )
        if "error" in s.answer:
            code = s.answer["error"]
            hints = {
                "background_tab_active": "Return to your original tab. Do not close the pending result.",
                "edge_window_required": "Keep a normal signed-in Edge window open.",
                "workspace_changed": "The temporary tab changed. Do not submit again. Check the pending ID.",
                "extension_reload_required": "Reload AI Studio CLI in edge://extensions/ once. Keep the dedicated tab open. Resume the same job.",
                "audio_export_unavailable": "The player does not offer an accessible file. Keep the original tab. Do not generate again.",
                "placeholder_audio": "The audio player only returned a placeholder. Keep the tab and resume.",
                "generation_failed": "The page reports a failure. For images the original tab is retained. Check status before any new generation.",
                "quota": "The site reported a limit. Wait for it to reset. Do not repeat Run.",
                "permission_denied": "The site denied this request. Check account and model access.",
                "blocked_by_model": "The model declined the request. Do not retry automatically.",
                "wrong_conversation": "Conversation changed. Check the original tab. No new request was sent by recovery.",
                "upload_failed": "An input upload failed before Run. Check the file and connection.",
                "media_access_denied": "Media access denied. Keep the original tab for recovery.",
                "timeout": "Result not ready. Use resume with the same ID. Do not click Run again.",
                "page_stalled": "The background page did not finish. Pause for the user before any foreground action.",
                "foreground_required_render": "Pause for the user to display the dedicated tab, wait for the result and minimize it again. Then resume the job.",
                "minimize_workspace": "Minimize the dedicated Edge window before continuing.",
                "billing_unknown": "No keyless indicator. Stopped before Run.",
                "foreground_required_live": "Live requires the user to control the microphone or camera.",
                "build_review_required": "Build is inspection only. No app was created.",
                "no_saved_tab": "The original tab is unavailable. Check the saved prompt before generating again.",
            }
            raise Fault(
                code,
                hints.get(
                    code,
                    "Check extension and model controls. Never auto-resubmit after commit.",
                ),
            )
        if s.committed and "text" not in s.answer and not s.pos:
            raise Fault("missing_result", "Keep the background tab open. Use resume.")
        return s.answer
