import unittest
from unittest.mock import patch
from types import SimpleNamespace

from handoff_check.ori import decode_stream, call_ori, OriError

MODEL = "x-ai/grok-4.7"


def grok():
    return [{"type": "text", "data": "{"}, {"type": "text", "data": "}"},
            {"type": "end", "sessionId": "private", "stopReason": "end_turn",
             "modelUsage": {MODEL: {}}, "usage": {"input_tokens": 42, "other": "private"}}]


def codex():
    return [{"type": "thread.started"},
            {"type": "item.completed", "item": {"type": "error", "severity": "warning",
             "message": "Model metadata for third-party ID not found."}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}},
            {"type": "turn.completed"}]


class OriTests(unittest.TestCase):
    def test_grok_chunks_and_reported_model(self):
        self.assertEqual(decode_stream("ori-grok", grok(), MODEL),
                         ("{}", {"model": MODEL, "usage": {"input_tokens": 42}}))

    def test_no_inferred_model(self):
        self.assertEqual(decode_stream("ori-codex", codex(), MODEL),
                         ("{}", {"model": None, "usage": {}}))

    def test_unexpected_model_or_tools(self):
        with self.assertRaises(OriError):
            decode_stream("ori-grok", grok(), "another-model")
        with self.assertRaises(OriError):
            decode_stream("ori-grok", [{"type": "tool_call"}] + grok(), MODEL)
        for kind in ("command_execution", "error", "file_change"):
            rows = codex()
            rows.insert(1, {"type": "item.completed", "item": {"type": kind}})
            with self.assertRaises(OriError):
                decode_stream("ori-codex", rows, MODEL)

    @patch("handoff_check.ori.subprocess.run")
    def test_error_does_not_print_stream(self, run):
        run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="private-value")
        with self.assertRaises(OriError) as error:
            call_ori("ori-codex", MODEL, "test")
        self.assertNotIn("private-value", str(error.exception))
