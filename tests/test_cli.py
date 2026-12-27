"""No live website or user browser required."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aistudio_cli import jobs as j
from aistudio_cli.jobs import Fault

from aistudio_cli import __main__ as cli
from aistudio_cli.bridge import job_deadline, proof


class CLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for obj, k, val in (
            (cli, "OUTPUT", self.base / "deliverables"),
            (j, "STORE", self.base / "receipts"),
        ):
            p = patch.object(obj, k, val)
            p.start()
            self.addCleanup(p.stop)

    def args(self, *tokens):
        return cli.parser().parse_args(tokens)

    def request(self, *tokens):
        return cli.prepare(self.args(*tokens))

    def test_video_reuse(self):
        spec, _, _ = self.request("video", "--prompt", " test ")
        self.assertEqual(spec["id"], self.request("video", "--prompt", "test")[0]["id"])
        self.assertNotEqual(
            spec["id"],
            self.request("video", "--prompt", "test", "--duration", "4")[0]["id"],
        )

    def test_video_inputs(self):
        for t in ["edit", "extend", "reference", "image"]:
            with self.assertRaises(Fault):
                self.request("video", "--prompt", "test", "--task", t)
        a = self.base / "a.jpg"
        a.write_bytes(b"a")
        b = self.base / "b.png"
        b.write_bytes(b"b")
        job = self.request(
            "video", "--prompt", "test", "--ref", str(a), "--ref", str(b)
        )[0]
        self.assertEqual("Reference to Video", job["settings"]["task"])
        self.assertEqual([0, 1], [i["index"] for i in job["files"]])

    def test_safe_model_and_dest(self):
        for flag, v in [
            ("--model", "../../new"),
            ("--model", "foo?bad=1"),
            ("--out-file", str(self.base / "outside.txt")),
            ("--temperature", "3"),
        ]:
            with self.assertRaises(Fault):
                self.request("chat", "--prompt", "one", flag, v)

    def test_param_identity(self):
        ids = [
            self.request("chat", "--prompt", "hi", "--thinking", v)[0]["id"]
            for v in ("Low", "High")
        ]
        self.assertNotEqual(*ids)
        self.assertNotIn(
            "private words",
            str(
                self.request(
                    "tts", "--text", "private words", "--style", "private words"
                )[2]
            ),
        )

    def test_broken_session_only_one_commit(self):
        def loss(spec, files, sink, journal, connect):
            journal("submitting", {})
            raise Fault("timeout", "mock")

        with patch.object(cli, "call", side_effect=loss) as request:
            for error in ["timeout", "already_submitted"]:
                with self.assertRaises(Fault) as ex:
                    cli.run(self.args("chat", "--prompt", "one"))
                self.assertEqual(error, ex.exception.code)
            request.assert_called_once()

    def test_restore_text_no_repeat(self):
        args = self.args("chat", "--prompt", "answer")
        spec, _, job = cli.prepare(args)
        with j.exclusive():
            j.record(
                job,
                state="waiting",
                url="https://aistudio.google.com/prompts/synthetic-test-id",
            )
        with patch.object(cli, "call", return_value={"text": "result"}) as req:
            cli.run(self.args("resume", job["id"]))
            self.assertTrue(req.call_args.args[0]["resume"])
            self.assertTrue(cli.run(args)["reused"])
            self.assertEqual(req.call_count, 1)
        self.assertEqual(Path(job["output"]).read_text(), "result")

    def test_no_commit_on_dry_run(self):
        with patch.object(cli, "call", return_value={"submitted": False}) as req:
            r = cli.run(self.args("image", "--prompt", "demo", "--dry-run"))
            self.assertFalse(r["submitted"])
            self.assertTrue(req.call_args.args[0]["dry"])
            self.assertFalse(list(j.STORE.glob("*.json")))

    def test_pairing_direction(self):
        self.assertNotEqual(proof(b"local", "edge:id"), proof(b"local", "server:id"))

    def test_probe_has_deadline(self):
        self.assertLess(
            job_deadline({"mode": "video", "timeout": 3600, "dry": True}), 90
        )
        self.assertGreater(job_deadline({"mode": "video", "timeout": 480}), 480)

    def test_audio_placeholder_rejected(self):
        import shutil
        import wave

        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg required")
        source = self.base / "source.wav"
        with wave.open(str(source), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(24000)
            f.writeframes(bytes(960))
        out = self.base / "voice.wav"
        with self.assertRaises(Fault) as err:
            cli.convert(source, out, "tts", {})
        self.assertEqual("placeholder_audio", err.exception.code)
        self.assertFalse(out.exists())
        self.assertFalse((self.base / ".source.verified.wav").exists())

    def test_unsaved_audio_resume_never_submits(self):
        spec, _, job = self.request("tts", "--text", "demo")
        with j.exclusive():
            j.record(job, state="waiting")
        with patch.object(
            cli, "call", side_effect=Fault("no_saved_tab", "no tab")
        ) as req:
            with self.assertRaises(Fault):
                cli.run(self.args("resume", job["id"]))
            self.assertTrue(req.call_args.args[0]["reuse"])
            self.assertTrue(req.call_args.args[0]["resume"])
            self.assertNotIn("prompt", req.call_args.args[0])

    def test_audio_required(self):
        with self.assertRaises(Fault):
            self.request("transcribe")
