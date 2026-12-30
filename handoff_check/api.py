"""Stateless text generation for one handoff step. No SDK or agent filesystem access."""

import json
import os
import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener


_ENDPOINTS = {
    "xai": ("https://api.grok.com/v1/responses", "XAI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
}
_MAX_BYTES = 1024 * 1024
_MAX_TOKENS = 2048


class ApiError(RuntimeError):
    """Safe to display without exposing request headers or response bodies."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ApiError("The API redirected the request. Refusing to forward credentials.")


def _post(endpoint, key, payload, timeout):
    req = Request(endpoint, data=json.dumps(payload).encode("utf-8"),
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    req.add_unredirected_header("Authorization", "Bearer " + key)
    try:
        with build_opener(_NoRedirect()).open(req, timeout=timeout) as response:
            body = response.read(_MAX_BYTES + 1)
        if len(body) > _MAX_BYTES:
            raise ApiError("API response exceeded the size limit.")
        return json.loads(body.decode("utf-8"))
    except HTTPError as exc:
        exc.close()
        raise ApiError(f"API returned HTTP {exc.code}.") from None
    except (OSError, HTTPException, ValueError, RecursionError, OverflowError):
        raise ApiError("API request failed or returned invalid JSON.") from None


def _response_text(data):
    if data.get("status") != "completed":
        raise ApiError("Grok did not complete the response.")
    # Ignore reasoning summaries and response identifiers.
    parts = [part["text"] for item in data["output"]
             if item["type"] == "message" and item.get("role") == "assistant"
             for part in item["content"] if part["type"] == "output_text"]
    return "".join(parts)


def _chat_text(data):
    choice = data["choices"][0]
    if choice.get("finish_reason") != "stop" or choice.get("error"):
        raise ApiError("OpenRouter did not finish a text response.")
    return choice["message"]["content"]


def call_api(provider: str, model: str, prompt: str, timeout: int = 90) -> tuple[str, dict]:
    """Make one isolated request and return the text and allowlisted run metadata."""
    if provider not in _ENDPOINTS:
        raise ApiError("Unknown API provider.")
    endpoint, env_name = _ENDPOINTS[provider]
    if not model or not re.fullmatch(r"[A-Za-z0-9._:+/-]{1,160}", model):
        raise ApiError("Specify a concrete model ID.")
    key = os.environ.get(env_name, "").strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ApiError(f"Set {env_name} to a valid API key.")
    if provider == "xai":
        payload = {"model": model, "input": prompt, "store": False,
                   "max_output_tokens": _MAX_TOKENS}
        token_fields = ("input_tokens", "output_tokens")
    else:
        payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": _MAX_TOKENS, "provider": {"allow_fallbacks": False}}
        token_fields = ("prompt_tokens", "completion_tokens")

    data = _post(endpoint, key, payload, timeout)
    if not isinstance(data, dict) or data.get("error"):
        raise ApiError("API returned an error or malformed result.")
    actual = data.get("model")
    # A model alias may resolve to a dated snapshot of the same model.
    if not isinstance(actual, str) or not re.fullmatch(
        re.escape(model) + r"(?:-(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}|[0-9]{4}))?", actual
    ):
        raise ApiError("API model was unreported or did not match the requested model.")
    try:
        answer = _response_text(data) if provider == "xai" else _chat_text(data)
    except (KeyError, IndexError, AttributeError, TypeError):
        raise ApiError("Malformed API response.") from None
    if not isinstance(answer, str) or not answer.strip():
        raise ApiError("No text in API response.")
    usage = data.get("usage")
    counts = {}
    if isinstance(usage, dict):
        for field, source in zip(("input_tokens", "output_tokens"), token_fields):
            value = usage.get(source)
            if type(value) is int and value >= 0:
                counts[field] = value
    return answer, {"model": actual, "usage": counts}
