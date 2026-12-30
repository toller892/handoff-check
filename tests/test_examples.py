"""Keep the checked-in examples independently verifiable without network access."""

import unittest
from pathlib import Path

from handoff_check.runner import verify


class ExampleTests(unittest.TestCase):
    def test_cli_comparison(self):
        root = Path(__file__).resolve().parents[1] / "examples"
        native = verify(root / "grok")
        peer = verify(root / "grok-to-codex")
        self.assertEqual(native["checkpoint_sha256"], peer["checkpoint_sha256"])
        self.assertTrue(peer["reused_checkpoint"])
        self.assertEqual(native["writer"], peer["writer"])
        self.assertEqual(native["writer"]["reported_model"], "x-ai/grok-4.7")
        self.assertEqual(peer["reader"], "ori-codex:x-ai/grok-4.7")
        for key, case in native["cases"].items():
            self.assertEqual(case["run"]["reported_model"], "x-ai/grok-4.7")
            self.assertEqual(case["decision"], peer["cases"][key]["decision"])
            self.assertIsNone(peer["cases"][key]["run"]["reported_model"])

    def test_mixed_reader(self):
        root = Path(__file__).resolve().parents[1] / "examples"
        native = verify(root / "grok")
        mixed = verify(root / "mixed")
        self.assertTrue(mixed["reused_checkpoint"])
        self.assertEqual(mixed["reader"], "ori-codex:openai/gpt-5.4-mini")
        self.assertEqual(native["checkpoint_sha256"], mixed["checkpoint_sha256"])
        for key, case in native["cases"].items():
            self.assertEqual(case["decision"], mixed["cases"][key]["decision"])
            self.assertIsNone(mixed["cases"][key]["run"]["reported_model"])
