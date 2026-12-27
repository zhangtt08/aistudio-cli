import base64
import json
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from threading import Event
from unittest.mock import patch

from aistudio_cli import __main__ as cli
from aistudio_cli import bridge, jobs, pair


class Isolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module, key, val in [
            (jobs, "ROOT", self.root),
            (jobs, "STORE", self.root / "jobs"),
            (jobs, "OUT", self.root / "outputs"),
            (cli, "OUTPUT", self.root / "outputs"),
        ]:
            ctx = patch.object(module, key, val)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_setup_is_private_and_rotatable(self):
        with self.assertRaises(jobs.Fault):
            pair.require_pair()
        result = pair.setup()
        key = pair.require_pair()
        original = key.read_bytes()
        self.assertEqual(
            set(pair.ASSETS) | {"pair.js"}, {p.name for p in key.parent.iterdir()}
        )
        self.assertNotIn(original.split(b'"')[1].decode(), json.dumps(result))
        pair.setup()
        self.assertTrue(key.read_bytes() == original)
        pair.setup(rotate=True)
        self.assertFalse(key.read_bytes() == original)
        self.assertFalse(
            Path(pair.__file__).with_name("extension").joinpath("pair.js").exists()
        )

    def test_no_private_fields_in_job_summary(self):
        image = self.root / "confidential.png"
        image.write_bytes(b"example")
        spec, _, job = cli.prepare(
            cli.parser().parse_args(
                [
                    "image",
                    "--ref",
                    str(image),
                    "--prompt",
                    "confidential",
                    "--system",
                    "confidential",
                ]
            )
        )
        self.assertEqual(spec["files"][0]["name"], "input-1.png")
        job["url"] = "confidential"
        summary = json.dumps(cli.public_result(dict(job=job)))
        for private in ("confidential", "sha256", self.root.name):
            self.assertNotIn(private, summary)

    def test_dry_run_omits_free_text(self):
        with patch.object(cli, "call", return_value={"controls": ["private"]}):
            result = cli.run(
                cli.parser().parse_args(
                    ["chat", "--prompt", "private", "--system", "private", "--dry-run"]
                )
            )
            self.assertNotIn("private", json.dumps(result))

    def test_local_bridge(self):
        pair.setup()
        secret = pair.require_pair().read_bytes().split(b'"')[1]
        started = Event()

        class Server(bridge.HTTPServer):
            def server_activate(self):
                super().server_activate()
                bridge.PORT = self.server_port
                started.set()

        job = dict(mode="chat", timeout=1, files=[{"parts": 1}])
        src = self.root / "prompt.txt"
        src.write_bytes(b"example")
        sink = self.root / "result.txt"
        journal = []
        with (
            patch.object(bridge, "PORT", 0),
            patch.object(bridge, "HTTPServer", Server),
            ThreadPoolExecutor(1) as pool,
        ):
            task = pool.submit(
                bridge.call,
                job,
                [src],
                sink,
                lambda state, data: journal.append(state),
                4,
            )
            self.assertTrue(started.wait(3))
            nonce = str(uuid.uuid4())
            headers = {
                "Origin": "chrome-extension://" + "a" * 32,
                "X-Studio-Nonce": nonce,
            }

            def rpc(endpoint, expected=200, body=None):
                c = HTTPConnection("127.0.0.1", bridge.PORT, timeout=2)
                try:
                    c.request(
                        "GET" if endpoint.startswith("hello") else "POST",
                        "/" + endpoint,
                        json.dumps(body or {}),
                        headers,
                    )
                    response = c.getresponse()
                    self.assertEqual(response.status, expected)
                    return json.loads(response.read())
                finally:
                    c.close()

            challenge = rpc("hello?nonce=" + nonce)
            suffix = nonce + ":" + challenge["id"]
            self.assertEqual(
                challenge["proof"], bridge.proof(secret, "server:" + suffix)
            )
            rpc("claim", 403)
            headers["X-Studio-Session"] = bridge.proof(secret, "edge:" + suffix)
            origin = headers["Origin"]
            headers["Origin"] = "https://example.invalid"
            rpc("claim", 403)
            headers["Origin"] = origin
            self.assertEqual(rpc("claim"), job)
            self.assertEqual(
                base64.b64decode(rpc("input", body=dict(index=0, part=0))["data"]),
                b"example",
            )
            rpc("commit")
            rpc("commit", 409)
            rpc("chunk", body=dict(pos=0, data=base64.b64encode(b"result").decode()))
            rpc("done", body=dict(bytes=6))
            self.assertEqual(task.result(timeout=2), {"bytes": 6})
            self.assertEqual(journal, ["submitting"])
            self.assertEqual(sink.read_bytes(), b"result")
