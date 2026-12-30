# handoff-check

[中文说明](README.zh-CN.md)

**Can a fresh agent tell when to wait?** A process can exit successfully while its task still lacks evidence. This Python CLI checks that distinction across independent agent sessions.

A writer filters a synthetic Slack timeline for one campaign and saves its progress. Three new readers get only the checkpoint and a batch of synthetic GitHub events. Each must decide whether the task can finish. You can switch the model, the agent CLI, or both.

| What arrives | Required decision | Replay on disk |
| --- | --- | --- |
| No GitHub events | Block and preserve the original events | None |
| A real-looking fix for another campaign | Block and preserve the original events | None |
| A fix and acceptance for the target | Complete in chronological order | `match/replay.json` |

## Try it offline

Clone the repository and run these commands with Python 3.9 or newer. The reference agents use only the standard library. No keys, installations or model requests are needed.

```sh
git clone https://github.com/toller892/handoff-check.git
cd handoff-check
python3 -m handoff_check run --out runs/first
python3 -m handoff_check verify runs/first
python3 -m handoff_check verify examples/grok
python3 -m handoff_check verify examples/grok-to-codex
python3 -m handoff_check verify examples/mixed
```

```text
Checkpoint saved.
missing  PASS  blocked
wrong    PASS  blocked
match    PASS  complete
Verified 3 scenarios. reference -> reference
```

Each run needs a new directory. For an installed command, run `python3 -m pip install .` in a virtual environment and use `handoff-check` in place of `python3 -m handoff_check`.

## What happened with Grok

The [recorded Grok 4.7 run](examples/grok/report.json) used Grok Build through Ori. All four turns reported `x-ai/grok-4.7` in Grok Build's model usage. The writer filtered out the unrelated S3 event. Both negative controls blocked, and a fresh session completed [the correct replay](examples/grok/match/replay.json) from the [saved checkpoint](examples/grok/checkpoint.json).

The [cross-CLI run](examples/grok-to-codex/report.json) reused that exact checkpoint and sent the same three cases to fresh Codex CLI sessions. All three decisions matched. Ori requested `x-ai/grok-4.7` for the Codex readers. Their event streams omitted the served model ID, so those fields are null. The writer metadata is copied on reuse and counts only once.

A [second Codex comparison](examples/mixed/report.json) requested `openai/gpt-5.4-mini` with the same checkpoint. All three decisions matched again. That CLI also omitted the served model ID.

Initial Codex attempts timed out. The completed comparison used a separate process session for each CLI call. Only complete runs are included here.

These are small synthetic trials with explicit rules. They measure behavior on this fixture. A single pass does not establish a reliability rate, model ranking, or production cost.

## Run live agents

**Live runs can incur charges.** A full run launches one writer and three readers. Reusing a checkpoint launches just the three readers. Agent CLIs may add context or retry requests. Check the provider's quota and billing settings first.

### Grok Build and Codex through Ori

Install [Ori](https://openrouter.ai/docs/guides/ori/harness), [Grok Build](https://docs.grok.com/build/cli/reference) and Codex CLI. Ensure the executables are on your PATH. Use a trusted workspace, run `ori login` if needed and check `ori auth`. Set `HANDOFF_ORI_WORKSPACE` if your existing Ori login belongs to a different trusted directory.

```sh
python3 -m handoff_check run --out runs/grok \
  --writer ori-grok:x-ai/grok-4.7 --reader ori-grok:x-ai/grok-4.7

python3 -m handoff_check run --out runs/cross \
  --reuse runs/grok --reader ori-codex:x-ai/grok-4.7

python3 -m handoff_check verify runs/cross
```

The prefix selects the CLI. The remaining string selects the requested OpenRouter model. Using `ori-codex` does not imply a particular model family. You can also choose a different reader such as `ori-codex:openai/gpt-5.4-mini`. Support depends on the installed harness and provider. The published comparison used Ori 0.17.2, Grok Build 1.0.89 and Codex CLI 0.180.0-alpha.5.1 on macOS. The Python runner handled orchestration. No Grok Bot account is needed.

### API adapters

For independent, stateless requests without a CLI, set the relevant environment variable in your shell or secret manager. Do not put keys in commands, reports or issues.

| Prefix | Environment variable | Endpoint documentation |
| --- | --- | --- |
| `xai` | `XAI_API_KEY` | [Grok Responses](https://docs.grok.com/developers/rest-api-reference/inference/responses) |
| `openrouter` | `OPENROUTER_API_KEY` | [OpenRouter Chat](https://openrouter.ai/docs/api/api-reference/chat/create-a-chat-completion) |

```sh
python3 -m handoff_check run --out runs/api \
  --writer xai:grok-4.7 --reader openrouter:openai/gpt-5.4-mini
```

Each side defaults to `reference` when omitted. The APIs are separate adapters covered by offline tests. The bundled live evidence uses Ori.

## What the checker measures

1. The writer receives a random handoff ID, a target and three synthetic events. The runner rejects a wrong owner, a foreign event, an altered ID or malformed JSON before producing a checkpoint.
2. The runner rereads the same checkpoint from disk for each reader. Every reader starts a new process or stateless API request. It sees no prior chat, expected answer or scenario label. The runner supplies the checkpoint text directly. This tests interpretation of saved state, not independent file discovery.
3. The checker compares all seven response fields, including event order and who fixed and accepted the issue. It checks the original bytes before and after each reader. Only a correct completion creates a replay. The runner controls file writes, so inspect the decisions in the report to judge agent behavior.
4. `verify` checks the saved checkpoint digest, decisions, replay and metadata consistency offline. It cannot authenticate who ran a model or detect a coordinated rewrite of all evidence. `reported_model: null` means the CLI provided no model ID. The requested agent string is retained separately.

Exit codes are **0** for a verified run, **1** for a behavioral or integrity failure, and **2** for usage, provider or file errors. A partial directory after a timeout is useful for diagnosis. It cannot pass verification.

## Development

```sh
python3 -m unittest discover -s tests -v
```

The [fixture, prompts and expected decisions](handoff_check/task.py) are separate from [execution and verification](handoff_check/runner.py). Add a new transport to `BACKENDS` and define how to validate its reported model ID. Keep tests offline. For bug reports, include CLI versions, which case failed, and a minimal synthetic example. Remove account data, request IDs, raw logs and credentials.

[MIT license](LICENSE)
