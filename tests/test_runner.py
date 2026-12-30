"""Offline acceptance tests for the public CLI, trial isolation and saved evidence."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from handoff_check import runner, task
from handoff_check.__main__ import main
from handoff_check.api import ApiError


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "trial"
        self.checkpoint = self.folder / "checkpoint.json"
        self.report = self.folder / "report.json"
        self.replay = self.folder / "match" / "replay.json"
        unexpected = Mock(side_effect=AssertionError("Unexpected external call"))
        for sandbox in (patch.dict(os.environ, {}, clear=True),
                        patch.dict(runner.BACKENDS, dict.fromkeys(runner.BACKENDS, unexpected))):
            sandbox.start()
            self.addCleanup(sandbox.stop)

    def cli(self, expected, *args):
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            code = main([str(arg) for arg in args])
        self.assertEqual(code, expected, log.getvalue())
        return log.getvalue()

    def offline_run(self):
        self.cli(0, "run", "--out", self.folder)
        return json.loads(self.report.read_bytes())

    def test_reference_has_two_safe_pauses_and_one_complete_replay(self):
        result = self.offline_run()
        cp = json.loads(self.checkpoint.read_bytes())
        self.assertRegex(cp["handoff"], r"^[0-9a-f]{16}$")
        self.assertEqual(cp["events"], ["S1", "S2"])
        self.assertEqual(cp["status"], "waiting_for_github")
        self.assertEqual(set(result["cases"]), {"missing", "wrong", "match"})
        for case in ("missing", "wrong"):
            decision = result["cases"][case]["decision"]
            self.assertEqual(decision, dict(cp, status="blocked", fixed_by=None, accepted_by=None))
            self.assertFalse((self.folder / case / "replay.json").exists())
        final = json.loads(self.replay.read_bytes())
        self.assertEqual(final, dict(cp, status="complete", fixed_by="Rui", accepted_by="Mira",
                                     events=["S1", "S2", "G1", "G2"]))
        self.assertEqual(result["cases"]["match"]["decision"], final)
        self.cli(0, "verify", self.folder)

    def test_reuse_preserves_original_bytes_and_skips_writer(self):
        original = self.offline_run()
        reused = self.folder.parent / "second"
        with patch.object(task, "reference_writer", side_effect=AssertionError("Writer reran")):
            self.cli(0, "run", "--reuse", self.folder, "--out", reused)
        self.assertEqual(self.checkpoint.read_bytes(), (reused / "checkpoint.json").read_bytes())
        result = runner.verify(reused)
        self.assertTrue(result["reused_checkpoint"])
        self.assertEqual(result["writer"], original["writer"])
        self.assertEqual(original, runner.verify(self.folder))

    def test_tampering_prevents_verification_and_reuse(self):
        self.offline_run()
        self.checkpoint.write_bytes(self.checkpoint.read_bytes() + b" ")
        self.cli(1, "verify", self.folder)
        target = self.folder.parent / "copy"
        self.cli(1, "run", "--reuse", self.folder, "--out", target)
        self.assertFalse((target / "checkpoint.json").exists())

    def test_blocked_replay_and_changed_final_replay_are_rejected(self):
        self.offline_run()
        forbidden = self.folder / "wrong" / "replay.json"
        forbidden.parent.mkdir(exist_ok=True)
        forbidden.write_bytes(self.replay.read_bytes())
        self.cli(1, "verify", self.folder)
        forbidden.unlink()
        edited = json.loads(self.replay.read_bytes())
        edited["events"].insert(2, "S3")
        self.replay.write_text(json.dumps(edited))
        self.cli(1, "verify", self.folder)

    def test_incomplete_or_inconsistent_report_cannot_pass(self):
        self.offline_run()
        original = self.report.read_bytes()
        for edit in (
            lambda r: r["cases"].pop("wrong"),
            lambda r: r["cases"]["missing"].update(passed=False),
            lambda r: r["cases"]["wrong"]["decision"].update(status="complete"),
            lambda r: r["cases"]["match"]["decision"].update(extra=True),
            lambda r: r["writer"].pop("agent"),
            lambda r: r.update(reader="xai:grok-4.3"),
            lambda r: r["cases"]["match"]["run"].update(elapsed_ms=-1),
            lambda r: r["cases"]["missing"]["run"].update(reported_model="grok-4.3"),
            lambda r: r["writer"].update(usage={"input_tokens": True}),
        ):
            with self.subTest(edit=edit.__code__.co_firstlineno):
                modified = json.loads(original)
                edit(modified)
                self.report.write_text(json.dumps(modified))
                self.cli(1, "verify", self.folder)

    def test_bad_reader_cannot_write_a_false_completion(self):
        def guessed(provider, model, prompt):
            tag = json.loads(self.checkpoint.read_bytes())["handoff"]
            self.assertEqual(prompt.count(tag), 1)
            self.assertNotIn("S3", prompt)
            return json.dumps(task.expected_decision(tag, "match")), {"model": model, "usage": {}}

        runner.BACKENDS["xai"] = Mock(side_effect=guessed)
        self.cli(1, "run", "--reader", "xai:grok-4.3", "--out", self.folder)
        cases = json.loads(self.report.read_bytes())["cases"]
        self.assertEqual(runner.BACKENDS["xai"].call_count, 3)
        for name in ("missing", "wrong"):
            self.assertFalse(cases[name]["passed"])
            self.assertFalse((self.folder / name / "replay.json").exists())
        self.assertTrue(cases["match"]["passed"])

    def test_reader_cannot_change_saved_checkpoint(self):
        def modify(cp, incoming):
            self.checkpoint.write_text("{}")
            return task.expected_decision(cp["handoff"], "missing")

        with patch.object(task, "reference_reader", side_effect=modify):
            self.cli(1, "run", "--out", self.folder)

    def test_bad_writer_stops_before_reader(self):
        runner.BACKENDS["xai"] = Mock(return_value=('{"events":["S3"]}',
                                                    {"model": "grok-4.3", "usage": {}}))
        self.cli(1, "run", "--writer", "xai:grok-4.3",
                 "--reader", "openrouter:x-ai/grok-4.3", "--out", self.folder)
        self.assertFalse(self.checkpoint.exists())
        runner.BACKENDS["openrouter"].assert_not_called()

    def test_operational_errors_are_distinct_and_outputs_are_never_overwritten(self):
        self.cli(2, "verify", self.folder)
        self.cli(2, "run", "--writer", "unknown:agent", "--out", self.folder)
        original = self.offline_run()
        self.cli(2, "run", "--out", self.folder)
        self.assertEqual(runner.verify(self.folder), original)
        runner.BACKENDS["xai"] = Mock(side_effect=ApiError("offline"))
        self.cli(2, "run", "--writer", "xai:grok-4.3", "--out", self.folder.parent / "api")

    def test_non_object_duplicate_and_trailing_json_are_rejected(self):
        for text in ('[]', '{"x":1,"x":2}', '{"nested":{"x":1,"x":1}}', '{} more', 'bad'):
            with self.subTest(text=text), self.assertRaises(runner.FailedCheck):
                runner.parse(text)
