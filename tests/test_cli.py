"""No live website or user browser required."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aistudio_cli.jobs import Fault

from aistudio_cli import __main__ as cli
from aistudio_cli import jobs as j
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

    def test_image_recovery_without_second_run(self):
        def simulate(spec, files, sink, journal, connect):
            if not spec.get("resume"):
                journal("submitting", {})
                sink.write_bytes(b"partial")
                raise Fault("minimize_workspace", "restored mid-download")
            self.assertTrue(spec["reuse"])
            self.assertNotIn("prompt", spec)
            self.assertFalse(files)
            self.assertFalse(sink.exists())
            sink.write_bytes(b"complete")
            return {"bytes": 8}

        def verify(source, out, mode, settings):
            return source, {"sha256": j.fingerprint(source)}

        with (
            patch.object(cli, "call", side_effect=simulate) as bridge,
            patch.object(cli, "convert", side_effect=verify),
        ):
            job = cli.run(self.args("image", "--prompt", "sample"))["job"]
            self.assertEqual(job["state"], "complete")
            self.assertEqual(bridge.call_count, 2)
            self.assertEqual(bridge.call_args_list[0].args[0]["id"], job["id"])
            self.assertEqual(bridge.call_args_list[1].args[0]["id"], job["id"])

    def test_saved_image_timeout_only_reloads_existing_result(self):
        link = "https://aistudio.google.com/prompts/synthetic-test-id"

        def simulate(spec, files, sink, journal, connect):
            if not spec.get("resume"):
                journal("submitting", {})
                journal("waiting", {"url": link})
                raise Fault("timeout", "hidden")
            self.assertEqual(spec["url"], link)
            self.assertTrue(spec["reuse"])
            self.assertNotIn("prompt", spec)
            if spec.get("reloadSaved"):
                raise Fault("saved_view_reloading", "refresh")
            sink.write_bytes(b"complete")
            return {"bytes": 8}

        with (
            patch.object(cli, "call", side_effect=simulate) as bridge,
            patch("time.sleep"),
            patch.object(
                cli,
                "convert",
                side_effect=lambda src, *args: (src, {"sha256": j.fingerprint(src)}),
            ),
        ):
            result = cli.run(self.args("image", "--prompt", "saved"))
            self.assertEqual(result["job"]["state"], "complete")
            self.assertEqual(bridge.call_count, 3)

    def test_changed_conversation_does_not_replace_saved_url(self):
        link = "https://aistudio.google.com/prompts/first-test-task"

        def simulate(spec, files, sink, journal, connect):
            journal("submitting", {})
            journal("waiting", {"url": link, "phase": "run_clicked"})
            journal("waiting", {"url": link + "-changed"})

        with patch.object(cli, "call", side_effect=simulate) as bridge:
            with self.assertRaises(Fault) as caught:
                cli.run(self.args("image", "--prompt", "moved"))
            self.assertEqual(caught.exception.code, "wrong_conversation")
            self.assertEqual(j.load(caught.exception.job_id)["url"], link)
            bridge.assert_called_once()

    def test_image_late_result_after_two_timeouts(self):
        requests = []

        def simulate(spec, files, sink, journal, connect):
            requests.append(spec)
            if len(requests) == 1:
                journal("submitting", {})
                journal("waiting", {"phase": "run_clicked"})
                raise Fault("timeout", "initial")
            self.assertTrue(spec["resume"] and spec["reuse"])
            self.assertEqual(spec["id"], requests[0]["id"])
            self.assertNotIn("prompt", spec)
            self.assertFalse(files)
            self.assertFalse(sink.exists())
            if len(requests) == 2:
                sink.write_bytes(b"incomplete")
                raise Fault("timeout", "collect")
            sink.write_bytes(b"recovered")
            return {"bytes": 9}

        with (
            patch.object(cli, "call", side_effect=simulate),
            patch("time.sleep"),
            patch.object(
                cli,
                "convert",
                side_effect=lambda src, *args: (src, {"sha256": j.fingerprint(src)}),
            ),
        ):
            result = cli.run(self.args("image", "--prompt", "late"))
        self.assertTrue(result["job"]["run_clicked"])
        self.assertEqual(result["job"]["collection_errors"], ["timeout", "timeout"])
        self.assertEqual(Path(result["job"]["output"]).read_bytes(), b"recovered")
        self.assertEqual(len(requests), 3)

    def test_persistent_failure_stays_recoverable_without_duplicate(self):
        def simulate(spec, files, sink, journal, connect):
            if not spec.get("resume"):
                journal("submitting", {})
                journal("waiting", {"phase": "run_clicked"})
            else:
                self.assertNotIn("prompt", spec)
                self.assertFalse(files)
                self.assertTrue(spec["reuse"])
                self.assertFalse(spec.get("reloadSaved"))
            raise Fault("generation_failed", "unknown")

        with patch.object(cli, "call", side_effect=simulate) as bridge:
            args = self.args("image", "--prompt", "persistent")
            with self.assertRaises(Fault) as failed:
                cli.run(args)
            self.assertEqual(failed.exception.code, "generation_failed")
            self.assertEqual(bridge.call_count, 2)
            with self.assertRaises(Fault) as duplicate:
                cli.run(args)
            self.assertEqual(duplicate.exception.code, "already_submitted")
            self.assertEqual(bridge.call_count, 2)

    def test_image_final_error_no_retry(self):
        for code in (
            "quota",
            "blocked_by_model",
            "permission_denied",
            "media_access_denied",
            "wrong_conversation",
        ):

            def simulate(spec, files, sink, journal, connect):
                journal("submitting", {})
                raise Fault(code, "final")

            with patch.object(cli, "call", side_effect=simulate) as bridge:
                with self.assertRaises(Fault) as failed:
                    cli.run(self.args("image", "--prompt", code))
                self.assertEqual(failed.exception.code, code)
                bridge.assert_called_once()

    def test_image_transfer_validation_during_collection(self):
        def simulate(spec, files, sink, journal, connect):
            if not spec.get("resume"):
                journal("submitting", {})
                sink.write_bytes(b"torn")
            else:
                self.assertFalse(sink.exists())
                sink.write_bytes(b"finished")
            return {"bytes": 8}

        with (
            patch.object(cli, "call", side_effect=simulate) as bridge,
            patch.object(
                cli,
                "convert",
                side_effect=lambda src, *args: (src, {"sha256": j.fingerprint(src)}),
            ),
        ):
            job = cli.run(self.args("image", "--prompt", "short"))["job"]
            self.assertEqual(bridge.call_count, 2)
            self.assertEqual(job["collection_errors"], ["short_result"])
            self.assertEqual(Path(job["output"]).read_bytes(), b"finished")

    def test_image_no_recovery_before_commit(self):
        with patch.object(
            cli, "call", side_effect=Fault("minimize_workspace", "early")
        ) as bridge:
            with self.assertRaises(Fault):
                cli.run(self.args("image", "--prompt", "sample"))
            bridge.assert_called_once()

    def test_batch_preflight_and_cap(self):
        path = self.base / "queue.json"
        args = self.args("batch", str(path))
        with patch.object(cli, "call") as bridge:
            path.write_text('[{"prompt":"a"},{"prompt":"b"}]')
            self.assertEqual(cli.run(args)["new_count"], 2)
            args.execute = True
            args.max_new = 1
            with self.assertRaisesRegex(Fault, "max-new"):
                cli.run(args)
            args.max_new = 2
            path.write_text('[{"prompt":"a"},{"prompt":"a"}]')
            with self.assertRaisesRegex(Fault, "repeats"):
                cli.run(args)
            path.write_text('[{"prompt":"a"},{"prompt":"b","bogus":true}]')
            with self.assertRaisesRegex(Fault, "row 2"):
                cli.run(args)
            bridge.assert_not_called()

    def test_ack_after_successful_verification(self):
        phases = []

        def exchange(job, files, sink, journal, connect):
            phases.append(job["mode"])
            if job["mode"] == "verified":
                record = j.load(job["id"])
                self.assertEqual(record["state"], "complete")
                self.assertTrue(Path(record["output"]).is_file())
                if len(phases) == 2:
                    raise Fault("extension_offline", "interrupted")
                return {"cleanup": "closed"}
            self.assertTrue(job["verifyLocal"])
            journal("submitting", {})
            return {"text": "done", "awaitingVerification": True}

        with patch.object(cli, "call", side_effect=exchange):
            r = cli.run(self.args("chat", "--prompt", "test"))
            self.assertEqual(r["cleanup"], "pending")
            r2 = cli.run(self.args("resume", r["job"]["id"]))
            self.assertEqual(r2["cleanup"], "closed")
            self.assertFalse(r2["submitted"])
            self.assertEqual(phases, ["chat", "verified", "verified"])

    def test_resume_after_verified_crash_never_reconnects(self):
        spec, _, job = self.request("image", "--prompt", "verified")
        out = Path(job["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name("." + spec["id"] + ".partial")
        stage = out.with_name("." + part.stem + ".verified.png")
        stage.write_bytes(b"expected verified content")
        with j.exclusive():
            j.record(job, state="verified", media={"sha256": j.fingerprint(stage)})
        with (
            patch.object(cli, "call") as network,
            patch.object(cli, "convert") as convert,
        ):
            result = cli.run(self.args("resume", spec["id"]))
            network.assert_not_called()
            convert.assert_not_called()
            self.assertTrue(result["reused"])
            self.assertFalse(result["submitted"])
        self.assertEqual(out.read_bytes(), b"expected verified content")
        self.assertEqual(j.load(spec["id"])["state"], "complete")

    def test_resume_stale_stage_is_never_published(self):
        spec, _, job = self.request("image", "--prompt", "incomplete")
        out = Path(job["output"])
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name("." + spec["id"] + ".partial")
        stage = out.with_name("." + part.stem + ".verified.png")
        stage.write_bytes(b"incomplete")
        part.write_bytes(b"transfer")
        with j.exclusive():
            j.record(job, state="received", received=part.stat().st_size)

        def encode(source, target, mode, settings):
            self.assertFalse(stage.exists())
            self.assertEqual(source.read_bytes(), b"transfer")
            stage.write_bytes(b"recomputed")
            return stage, {"sha256": j.fingerprint(stage)}

        with (
            patch.object(cli, "call") as network,
            patch.object(cli, "convert", side_effect=encode),
        ):
            cli.run(self.args("resume", spec["id"]))
            network.assert_not_called()
        self.assertEqual(out.read_bytes(), b"recomputed")
        self.assertEqual(
            next(out.parent.glob(stage.name + ".interrupted-*")).read_bytes(),
            b"incomplete",
        )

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
