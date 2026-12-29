"""Offline full-extension test. Requires Chromium and Playwright, never a login."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aistudio_cli import __main__ as cli
from aistudio_cli import bridge, jobs, pair


async def main(home):
    jobs.ROOT = home
    jobs.OUT = cli.OUTPUT = home / "outputs"
    jobs.STORE = home / "jobs"
    folder = Path(pair.setup()["extension"])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        bridge.PORT = sock.getsockname()[1]
    for name in ("manifest.json", "worker.js"):
        file = folder / name
        file.write_text(
            file.read_text(encoding="utf8").replace("31947", str(bridge.PORT)),
            encoding="utf8",
        )
    clicks = []
    html = """<!doctype html><meta charset=utf-8>
      <button data-test-id=model-name>gemini-nano-banana-3</button>
      <button>No API key selected</button>
      <div role=combobox aria-label="Aspect ratio">Auto</div>
      <textarea aria-label="Enter a prompt"></textarea>
      <button id="go">Run Ctrl</button>
      <div role="alert">Previous autosave failed</div>
      <script>
      document.querySelector('#go').onclick=()=>{
        console.log('mock-run');
        const box=document.createElement('ms-chat-turn');
        box.className='agent-turn model';
        box.style.display='block';
        document.body.append(box);
        const c=document.createElement("canvas");
        c.width=c.height=256;
        c.getContext('2d').fillRect(0,0,180,180);
        const img=document.createElement('img');
        img.alt="generated image";
        img.src=c.toDataURL();
        const input=document.querySelector("textarea").value;
        if(input.startsWith("terminal ")){
          const msg=document.createElement("div");
          msg.setAttribute("role","alert");
          msg.textContent=input.slice(9);
          document.body.append(msg);
        }else if(input==="fixture 0" || input==="fixture 1"){
          const msg=document.createElement("div");
          msg.setAttribute("role","alert");
          msg.textContent="Image generation failed";
          document.body.append(msg);
          const delay=input==="fixture 0"?1400:11000;
          setTimeout(()=>{msg.remove();box.append(img)},delay);
        }else if(input==="fixture 2"){
          const msg=document.createElement("div");
          msg.setAttribute("role","alert");
          msg.textContent="Failed to save";
          document.body.append(msg);
          box.append(img);
        }else box.append(img);
      };</script>"""

    async def handle(reader, writer):
        try:
            await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n"
            + html.encode()
        )
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    origin = "http://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
    for name in ("worker.js", "studio.js", "turn-layout.js"):
        file = folder / name
        file.write_text(
            file.read_text(encoding="utf8").replace(
                "https://aistudio.google.com", origin
            ),
            encoding="utf8",
        )
    async with server, async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            str(home / "profile"),
            channel="chromium",
            executable_path=os.environ.get("TEST_CHROMIUM"),
            headless=True,
            args=[
                f"--disable-extensions-except={folder}",
                f"--load-extension={folder}",
                "--disable-background-networking",
            ],
        )
        try:
            ctx.on(
                "console", lambda m: clicks.append(1) if m.text == "mock-run" else None
            )
            start = ctx.pages[0]
            worker = (
                ctx.service_workers[0]
                if ctx.service_workers
                else await ctx.wait_for_event("serviceworker", timeout=10000)
            )

            async def invoke(*items):
                args = cli.parser().parse_args([*items, "--connect", "8"])
                try:
                    return await asyncio.to_thread(cli.run, args)
                except jobs.Fault as e:
                    print(e.code, flush=True)
                    raise

            d = await invoke("doctor")
            print(d, flush=True)
            assert d["route"] == "background-tab" and not d["pending"]
            for i in range(3):
                now = time.monotonic()
                response = await invoke(
                    "image", "--prompt", f"fixture {i}", "--timeout", "18"
                )
                print(
                    i,
                    response["cleanup"],
                    response["job"]["state"],
                    round(time.monotonic() - now, 3),
                    flush=True,
                )
                assert response["cleanup"] == "closed"
                assert response["job"]["run_clicked"]
                if i == 1:
                    assert response["job"]["collection_errors"] == ["generation_failed"]
                else:
                    assert not response["job"].get("collection_errors")
                assert (
                    await invoke("image", "--prompt", f"fixture {i}", "--timeout", "18")
                )["reused"]
                assert ctx.pages == [start]
                assert (
                    await worker.evaluate(
                        "async()=> (await chrome.windows.getAll()).length"
                    )
                    == 1
                )
            path = home / "batch.json"
            path.write_text(
                json.dumps([{"prompt": f"batch item {i}"} for i in range(5)])
            )
            assert (await invoke("batch", str(path)))["new_count"] == 5
            result = await invoke("batch", str(path), "--execute", "--max-new", "5")
            print("Batch", result["elapsed_s"], [r["cleanup"] for r in result["rows"]])
            assert all(
                r["cleanup"] == "closed" and r["submitted"] for r in result["rows"]
            )
            reuse = await invoke("batch", str(path), "--execute", "--max-new", "0")
            assert not reuse["submitted"]
            print("Reuse", reuse["elapsed_s"])
            assert ctx.pages == [start]
            assert len(clicks) == 8, len(clicks)
            from unittest.mock import patch

            with patch.object(
                cli, "convert", side_effect=jobs.Fault("invalid_image", "test")
            ):
                try:
                    await invoke(
                        "image",
                        "--prompt",
                        "simulated decode failure",
                        "--timeout",
                        "18",
                    )
                except jobs.Fault as exc:
                    assert exc.code == "invalid_image"
                    pending_id = exc.job_id
                else:
                    raise AssertionError("corruption was accepted")
            assert (await invoke("doctor"))["pending"] == pending_id
            assert len(ctx.pages) == 2
            recovered = await invoke("resume", pending_id, "--timeout", "18")
            assert not recovered["submitted"] and recovered["cleanup"] == "closed"
            assert len(clicks) == 9 and ctx.pages == [start]
            print(
                "Failed verification retained the tab. Resume succeeded without a repeat click."
            )
            assert not (await invoke("doctor"))["pending"]
            for message, code in (
                ("已超出配额", "quota"),
                ("Permission denied", "permission_denied"),
                ("Blocked by safety", "blocked_by_model"),
            ):
                before = len(clicks)
                try:
                    await invoke(
                        "image", "--prompt", "terminal " + message, "--timeout", "18"
                    )
                except jobs.Fault as exc:
                    assert exc.code == code
                else:
                    raise AssertionError("terminal error ignored")
                assert len(clicks) == before + 1
                assert ctx.pages == [start]
                assert not (await invoke("doctor"))["pending"]
            print("PASS 9 images and 3 terminal errors, 12 clicks, no pending jobs.")
        finally:
            await ctx.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(main(Path(tmp)))
