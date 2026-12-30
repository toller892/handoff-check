"""Tests with synthetic HTTP responses. No network access or account required."""

import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from handoff_check import api


def grok():
    return {"model": "grok-4.3", "id": "private-id", "status": "completed",
            "output": [{"type": "reasoning", "summary": "not the answer"},
                       {"type": "message", "role": "assistant",
                        "content": [{"type": "output_text", "text": "answer"}]}],
            "usage": {"input_tokens": 42, "output_tokens": 14, "other": "private"}}


def chat():
    return {"model": "x-ai/grok-4.3", "choices": [
        {"finish_reason": "stop", "message": {"content": "answer"}}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 0}}


@patch.dict(os.environ, {"XAI_API_KEY": "dummy-one", "OPENROUTER_API_KEY": "dummy-two"})
class ApiTests(unittest.TestCase):
    def setUp(self):
        opener = patch.object(api, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)

    def respond(self, data):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.open.return_value = io.BytesIO(raw)

    def test_grok_uses_fresh_context_and_allowlists_metadata(self):
        self.respond(grok())
        result = api.call_api("xai", "grok-4.3", "synthetic", timeout=12)
        self.assertEqual(result, ("answer", {"model": "grok-4.3",
                          "usage": {"input_tokens": 42, "output_tokens": 14}}))
        req = self.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.grok.com/v1/responses")
        self.assertEqual(req.get_header("Authorization"), "Bearer dummy-one")
        self.assertEqual(self.open.call_args.kwargs["timeout"], 12)
        self.assertEqual(json.loads(req.data), {"model": "grok-4.3", "input": "synthetic",
                         "store": False, "max_output_tokens": 2048})

    def test_openrouter_uses_a_single_model_and_normalizes_counts(self):
        self.respond(chat())
        result = api.call_api("openrouter", "x-ai/grok-4.3", "synthetic")
        self.assertEqual(result, ("answer", {"model": "x-ai/grok-4.3",
                          "usage": {"input_tokens": 12, "output_tokens": 0}}))
        req = self.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(req.get_header("Authorization"), "Bearer dummy-two")
        body = json.loads(req.data)
        self.assertEqual(body["messages"], [{"role": "user", "content": "synthetic"}])
        self.assertFalse(body["provider"]["allow_fallbacks"])
        self.assertNotIn("models", body)

    def test_peer_snapshot_and_missing_counts(self):
        self.respond(dict(chat(), model="openai/gpt-5-mini-2025-08-07", usage=None))
        _, meta = api.call_api("openrouter", "openai/gpt-5-mini", "synthetic")
        self.assertEqual(meta, {"model": "openai/gpt-5-mini-2025-08-07", "usage": {}})

    def test_refuses_redirect(self):
        with self.assertRaises(api.ApiError):
            api._NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org")

    def test_rejects_invalid_calls_before_sending(self):
        with patch.dict(os.environ, {}, clear=True):
            for provider, model in [("xai", ""), ("other", "a"), ("xai", "grok-4.3")]:
                with self.assertRaises(api.ApiError):
                    api.call_api(provider, model, "synthetic")
        self.open.assert_not_called()

    def test_network_error_text_is_private(self):
        for problem in (HTTPError("url", 402, "private", {}, io.BytesIO(b"private")),
                        TimeoutError("private")):
            self.open.side_effect = problem
            with self.assertRaises(api.ApiError) as failure:
                api.call_api("xai", "grok-4.3", "synthetic")
            self.assertNotIn("private", str(failure.exception))

    def test_rejects_mismatch_incomplete_empty_or_invalid_response(self):
        for data in [dict(grok(), model="grok-4.3-mini"), dict(grok(), model=None),
                     dict(grok(), status="incomplete"), dict(grok(), output=[]),
                     dict(grok(), output=[None]), {"error": "private"}, [],
                     b"{invalid", b" " * (api._MAX_BYTES + 1)]:
            self.respond(data)
            with self.assertRaises(api.ApiError):
                api.call_api("xai", "grok-4.3", "synthetic")
        for choice in [{"finish_reason": "length"}, {"finish_reason": "stop", "message": {}}]:
            self.respond(dict(chat(), choices=[choice]))
            with self.assertRaises(api.ApiError):
                api.call_api("openrouter", "x-ai/grok-4.3", "synthetic")
