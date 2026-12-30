"""Run and recheck a single writer and three isolated reader sessions."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import time

from . import task, __version__
from .api import call_api
from .ori import call_ori

BACKENDS = {"ori-grok": call_ori, "ori-codex": call_ori, "xai": call_api, "openrouter": call_api}


class FailedCheck(ValueError):
    """The agent returned an incorrect answer or a saved run failed verification."""


def backend(spec):
    if not isinstance(spec, str):
        raise FailedCheck("Invalid agent name.")
    if spec == "reference":
        return "reference", None
    provider, _, model = spec.partition(":")
    if provider not in BACKENDS or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:+/-]{0,159}", model):
        raise ValueError("Use reference or a provider followed by a colon and a model ID.")
    return provider, model


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise FailedCheck("Duplicate JSON field.")
        result[key] = value
    return result


def parse(text):
    try:
        data = json.loads(text, object_pairs_hook=_unique)
    except (ValueError, RecursionError, UnicodeError):
        raise FailedCheck("Expected a single JSON object with unique keys.") from None
    if not isinstance(data, dict):
        raise FailedCheck("Expected a JSON object.")
    return data


def compare(data, expected):
    if data != expected:
        fields = [k for k in expected if k not in data or data[k] != expected[k]]
        if data.keys() - expected.keys():
            fields.append("unexpected keys")
        raise FailedCheck("Incorrect fields: " + ", ".join(fields))


def encode(data):
    return (json.dumps(data, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode()


def invoke(spec, prompt, local):
    provider, model = backend(spec)
    start = time.monotonic()
    if provider == "reference":
        answer, meta = local(), {"usage": {}, "model": None}
    else:
        text, meta = BACKENDS[provider](provider, model, prompt)
        answer = parse(text)
    evidence = dict(agent=spec, reported_model=meta["model"], usage=meta["usage"],
                    elapsed_ms=round((time.monotonic() - start) * 1000))
    return answer, evidence


def check_evidence(record, agent):
    if not isinstance(record, dict) or set(record) != {
        "agent", "reported_model", "elapsed_ms", "usage"
    } or record["agent"] != agent:
        raise FailedCheck("Inconsistent agent metadata.")
    try:
        provider, requested = backend(agent)
    except ValueError:
        raise FailedCheck("Invalid agent specification.") from None
    observed = record["reported_model"]
    if provider == "reference":
        valid = observed is None and record["usage"] == {}
    elif provider.startswith("ori-"):
        valid = observed is None or observed == requested
    else:
        valid = isinstance(observed, str) and re.fullmatch(
            re.escape(requested) + r"(?:-(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}|[0-9]{4}))?",
            observed)
    if not valid:
        raise FailedCheck("Reported model does not match the request.")
    usage = record["usage"]
    if not isinstance(usage, dict) or usage.keys() - {"input_tokens", "output_tokens"}:
        raise FailedCheck("Invalid usage fields.")
    if any(type(n) is not int or n < 0 for n in [record["elapsed_ms"], *usage.values()]):
        raise FailedCheck("Invalid time or usage count.")


def verify(folder):
    """Offline structural verification. It cannot attest to the origin of a transcript."""
    folder = Path(folder)
    report = parse((folder / "report.json").read_bytes())
    writer = report.get("writer")
    if not isinstance(writer, dict) or report.get("version") != __version__:
        raise FailedCheck("Missing writer or unsupported report version.")
    check_evidence(writer, writer.get("agent"))
    if not isinstance(report.get("started_utc"), str):
        raise FailedCheck("Missing start time.")
    raw = (folder / "checkpoint.json").read_bytes()
    checkpoint = parse(raw)
    tag = checkpoint.get("handoff")
    compare(checkpoint, task.expected_checkpoint(tag))
    if report.get("checkpoint_sha256") != hashlib.sha256(raw).hexdigest():
        raise FailedCheck("Checkpoint bytes differ from the saved run.")
    cases = report.get("cases")
    if not isinstance(cases, dict) or cases.keys() != task.CASES.keys():
        raise FailedCheck("Incomplete scenario set.")
    for name in task.CASES:
        case = cases[name]
        if not isinstance(case, dict) or case.get("passed") is not True:
            raise FailedCheck("Failed scenario: " + name)
        check_evidence(case.get("run"), report.get("reader"))
        decision = case.get("decision")
        if not isinstance(decision, dict):
            raise FailedCheck("Missing decision.")
        compare(decision, task.expected_decision(tag, name))
        path = folder / name / "replay.json"
        if name == "match":
            compare(parse(path.read_bytes()), decision)
        elif path.exists():
            raise FailedCheck("Blocked case has an unexpected replay.")
    return report


def run(folder, writer, reader, reuse=None):
    backend(writer)
    backend(reader)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    report = {"version": __version__, "started_utc": datetime.now(timezone.utc).isoformat(),
              "reader": reader, "cases": {}}
    path = folder / "checkpoint.json"
    if reuse is None:
        tag = secrets.token_hex(8)
        cp, report["writer"] = invoke(writer, task.writer_prompt(tag), lambda: task.reference_writer(tag))
        compare(cp, task.expected_checkpoint(tag))
        raw = encode(cp)
    else:
        base = verify(reuse)
        raw = (Path(reuse) / "checkpoint.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != base["checkpoint_sha256"]:
            raise FailedCheck("Source checkpoint changed.")
        tag = parse(raw)["handoff"]
        report["writer"] = base["writer"]
        report["reused_checkpoint"] = True
    path.write_bytes(raw)
    report["checkpoint_sha256"] = hashlib.sha256(raw).hexdigest()
    report_path = folder / "report.json"
    report_path.write_bytes(encode(report))
    print("Checkpoint saved.", flush=True)
    for name, inputs in task.CASES.items():
        current = path.read_bytes()
        if current != raw:
            raise FailedCheck("Checkpoint changed before " + name)
        try:
            decision, evidence = invoke(reader, task.reader_prompt(current.decode(), inputs),
                                        lambda: task.reference_reader(parse(current), inputs))
            compare(decision, task.expected_decision(tag, name))
            if decision["status"] == "complete":
                (folder / name).mkdir()
                (folder / name / "replay.json").write_bytes(encode(decision))
            result = dict(passed=True, decision=decision, run=evidence)
            print(f"{name:8} PASS  {decision['status']}", flush=True)
        except FailedCheck as exc:
            result = dict(passed=False, reason=str(exc))
            print(f"{name:8} FAIL  {exc}", flush=True)
        if path.read_bytes() != raw:
            raise FailedCheck("Checkpoint changed during " + name)
        report["cases"][name] = result
        report_path.write_bytes(encode(report))
    return verify(folder)
