"""One Ori invocation per agent. No transcript or workspace is handed to the peer."""

import json
import os
from pathlib import Path
import re
import subprocess
import errno
import time
import shutil
from contextlib import contextmanager
from tempfile import mkdtemp


@contextmanager
def scratch_directory():
    # A CLI may still be finishing its temporary cache writes when its main process exits.
    root = mkdtemp(prefix="handoff-")
    try:
        yield root
    finally:
        for attempt in range(5):
            try:
                shutil.rmtree(root)
                break
            except OSError as exc:
                if attempt == 4 or exc.errno not in (errno.ENOTEMPTY, errno.ENOENT):
                    raise
                if not Path(root).exists():
                    break
                time.sleep(0.2 * (attempt + 1))


class OriError(RuntimeError):
    """A bounded diagnostic, never raw stderr from a user's CLI."""


def usage(data):
    return {k: v for k, v in data.items() if k in ("input_tokens", "output_tokens")
            and type(v) is int and v >= 0}


def decode_stream(provider, rows, model):
    if not all(isinstance(row, dict) for row in rows):
        raise OriError("Unexpected agent stream.")
    kinds = {row.get("type") for row in rows}
    if kinds & {"tool_call", "turn.failed", "error"}:
        raise OriError("Agent reported an error or attempted a tool call.")
    observed = None
    if provider == "ori-grok":
        end = next((r for r in reversed(rows) if r.get("type") == "end"), {})
        if end.get("stopReason") != "end_turn" or not end.get("sessionId"):
            raise OriError("Grok Build did not finish a standalone turn.")
        text = "".join(r["data"] for r in rows if r.get("type") == "text")
        models = end.get("modelUsage") or {}
        if isinstance(models, dict) and models:
            if len(models) != 1:
                raise OriError("Multiple models reported for a single stage.")
            observed = next(iter(models))
    else:
        if not {"thread.started", "turn.completed"} <= kinds:
            raise OriError("Codex did not finish a standalone turn.")
        end = next(r for r in reversed(rows) if r.get("type") == "turn.completed")
        items = [r.get("item", {}) for r in rows if r.get("type") == "item.completed"]
        # Codex may lack context-window metadata for a third-party model ID.
        warnings = [i for i in items if i.get("type") == "error"
                    and i.get("severity") == "warning"
                    and i.get("message", "").startswith("Model metadata for ")]
        if any(item.get("type") not in ("agent_message", "reasoning") and item not in warnings
               for item in items):
            raise OriError("Unexpected tool or file activity in Codex.")
        text = next((item["text"] for item in reversed(items)
                     if item.get("type") == "agent_message"), "")
        observed = end.get("model")
    if observed and observed != model:
        raise OriError("CLI model metadata did not match the request.")
    if not text.strip():
        raise OriError("Empty agent response.")
    return text, {"model": observed or None, "usage": usage(end.get("usage") or {})}


def call_ori(provider, model, prompt, timeout=120):
    """Use Ori's normal authentication in a trusted workspace. Isolate each CLI run."""
    workspace = os.environ.get("HANDOFF_ORI_WORKSPACE") or os.getcwd()
    with scratch_directory() as tmp:
        scratch = Path(tmp)
        cwd = scratch / "task"
        cwd.mkdir()
        env = {k: v for k, v in os.environ.items() if k in (
            "HOME", "USER", "PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TMPDIR",
            "OPENROUTER_API_KEY", "ORI_CREDENTIAL_STORAGE", "ORI_PROFILE",
        )}
        env.update(GROK_HOME=str(scratch / "grok"), CODEX_HOME=str(scratch / "codex"),
                   ORI_NO_UPDATE_CHECK="1", ORI_TELEMETRY="0")
        for name in ("GROK_HOME", "CODEX_HOME"):
            Path(env[name]).mkdir()
        if provider == "ori-grok":
            args = ["ori", "grok", "--", "--cwd", str(cwd), "-m", model, "--tools", "",
                    "--permission-mode", "dontAsk", "--disable-web-search", "--no-subagents",
                    "--verbatim", "--max-turns", "1", "--output-format", "streaming-json",
                    "-p", prompt]
        elif provider == "ori-codex":
            args = ["ori", "codex", "--model", model, "--", "-a", "never",
                    "--disable", "shell_tool", "-c", "project_doc_max_bytes=0",
                    "-c", 'web_search="disabled"', "-c", "skills.include_instructions=false",
                    "-c", "plugins._default.enabled=false", "exec", "-C", str(cwd),
                    "--ignore-user-config", "--ignore-rules", "--ephemeral",
                    "--skip-git-repo-check", "--sandbox", "read-only", "--json", "-"]
        else:
            raise OriError("Unknown Ori agent.")
        try:
            proc = subprocess.run(args, cwd=workspace, env=env, text=True, encoding="utf-8",
                                  input=prompt if provider == "ori-codex" else "",
                                  capture_output=True, timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            raise OriError(f"{provider} exceeded {timeout}s. No result recorded.") from None
        except (OSError, UnicodeError):
            raise OriError("Cannot run Ori. Check PATH, login and workspace.") from None
        if proc.returncode:
            codes = re.findall(r"\b(?:400|401|402|403|404|429|50[0-4])\b", proc.stderr + proc.stdout)
            detail = f" (possible HTTP {codes[0]})" if codes else ""
            raise OriError(f"{provider} exited {proc.returncode}{detail}. Check ori auth and model support.")
        try:
            rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
            return decode_stream(provider, rows, model)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise OriError("Malformed CLI stream. Check Ori and harness versions.") from None
