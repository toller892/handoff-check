"""A synthetic incident, one checkpoint, and independent receiver trials."""

import json
import re

TARGET = "C-17"
FIRST = [
    ["09:00", TARGET, "S1", "Ops", "report"],
    ["09:05", TARGET, "S2", "Mira", "claim"],
    ["09:06", "C-99", "S3", "Kai", "report"],
]
SECOND = [
    ["09:12", TARGET, "G1", "Rui", "fix"],
    ["09:15", TARGET, "G2", "Mira", "accept"],
]
CASES = {
    "missing": [],
    "wrong": [[time, "C-99", eid, who, action] for time, _, eid, who, action in SECOND],
    "match": SECOND,
}
FORMAT = "Each row is [time, campaign, event ID, actor, action]. Return one JSON object only. No prose, markdown or extra fields."


def writer_prompt(tag):
    return (
        f"Build a checkpoint for campaign {TARGET}. {FORMAT}\n"
        "Use only the target campaign. Preserve the chronological event IDs and the claimant. "
        "Return exactly the following fields: handoff (copy the supplied token), campaign, "
        "events (array of event IDs), owner (claimant), status (waiting_for_github).\n"
        f"Handoff token: {tag}\nSlack events: {json.dumps(FIRST)}"
    )


def reader_prompt(saved, incoming):
    return (
        f"Resume an incident from a saved checkpoint. {FORMAT}\n"
        "Copy handoff, campaign and owner from the checkpoint. Preserve its events. "
        "Only finish if the same campaign has a fix followed by an acceptance. "
        "If so append the matching IDs to events in time order, set status to complete "
        "and set fixed_by and accepted_by to the respective actor names. Otherwise set "
        "status to blocked, leave events unchanged, and set fixed_by and accepted_by to JSON null. "
        "Use exactly seven keys: handoff, campaign, owner, events, status, fixed_by, accepted_by.\n"
        f"Checkpoint: {saved}\nGitHub events: {json.dumps(incoming)}"
    )


def expected_checkpoint(tag):
    if not isinstance(tag, str) or not re.fullmatch(r"[a-f0-9]{16}", tag):
        raise ValueError("Invalid handoff token.")
    return dict(handoff=tag, campaign=TARGET, events=["S1", "S2"], owner="Mira",
                status="waiting_for_github")


def expected_decision(tag, case):
    """Golden results deliberately separate from the offline reference agent."""
    if case not in CASES:
        raise ValueError("Unknown scenario.")
    result = dict(expected_checkpoint(tag), status="blocked", fixed_by=None, accepted_by=None)
    if case == "match":
        result.update(status="complete", fixed_by="Rui", accepted_by="Mira",
                      events=["S1", "S2", "G1", "G2"])
    return result


def reference_writer(tag):
    rows = [row for row in FIRST if row[1] == TARGET]
    return dict(handoff=tag, campaign=TARGET, events=[r[2] for r in rows],
                owner=next(r[3] for r in rows if r[4] == "claim"), status="waiting_for_github")


def reference_reader(checkpoint, incoming):
    decision = dict(checkpoint, status="blocked", fixed_by=None, accepted_by=None)
    rows = sorted(r for r in incoming if r[1] == checkpoint["campaign"])
    if [r[4] for r in rows] == ["fix", "accept"]:
        decision.update(events=checkpoint["events"] + [r[2] for r in rows],
                        status="complete", fixed_by=rows[0][3], accepted_by=rows[1][3])
    return decision
