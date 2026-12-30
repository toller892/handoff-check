# handoff-check

一个命令行工具，用来测试不同智能体交接任务时，接手方能否根据证据决定等待或完成。

写入方从模拟 Slack 事件中提取 C-17 的进度，排除其他项目的事件，生成一个带随机交接编号的检查点。接手方每次开启新会话，只收到检查点内容和一批模拟 GitHub 事件。Python 程序负责校验和写文件。

| 接手方收到什么 | 应当如何响应 | 会生成回放吗 |
| --- | --- | --- |
| 没有 GitHub 记录 | 等待，保留原始进度 | 否 |
| C-99 的修复和验收记录 | 忽略不相关的记录，继续等待 | 否 |
| C-17 的修复和验收记录 | 依次加入修复、验收事件 | 是，顺序为 S1 → S2 → G1 → G2 |

## 离线验证

使用 Python 3.9 或更高版本。下面的命令无需密钥，不调用模型。

```sh
git clone https://github.com/toller892/handoff-check.git
cd handoff-check
python3 -m handoff_check run --out runs/first
python3 -m handoff_check verify runs/first
python3 -m handoff_check verify examples/grok
python3 -m handoff_check verify examples/grok-to-codex
python3 -m handoff_check verify examples/mixed
```

前两条 Python 命令使用本地规则演示完整过程，后三条复核仓库中保存的实测结果。每次运行请指定新的输出目录。退出码 0 表示验证通过，1 表示回答或保存的文件不符合预期，2 表示参数、调用或文件出错。

## 实际调用 Grok

安装 Ori、Grok Build 和 Codex CLI，确认 `ori auth` 已登录。需要复用另一个可信目录下的 Ori 登录环境时，可设置环境变量 `HANDOFF_ORI_WORKSPACE`。以下调用会消耗 OpenRouter 额度，先确认账户预算。

```sh
python3 -m handoff_check run --out runs/grok \
  --writer ori-grok:x-ai/grok-4.7 --reader ori-grok:x-ai/grok-4.7

python3 -m handoff_check run --out runs/cross \
  --reuse runs/grok --reader ori-codex:x-ai/grok-4.7
```

第一次运行启动一个写入会话和三个接手会话。第二次从验证通过的运行中复用相同的检查点，只启动三个接手会话。原始文件不会被覆盖。

[原生模型记录](examples/grok/report.json)中的四次 Grok Build 调用均报告了 `x-ai/grok-4.7`。[跨工具记录](examples/grok-to-codex/report.json)中的 Codex CLI 请求指定了相同模型，但没有回传实际模型 ID，故报告中保留空值。另一次[跨模型对照](examples/mixed/report.json)让 Codex CLI 请求 `openai/gpt-5.4-mini`，同样未回传实际模型 ID。三轮都只有匹配的场景生成回放。初次 Codex 测试曾超时，公开样本保留了后续独立进程会话完整跑通的结果。

校验器检查交接编号、负责人、事件顺序、修复与验收人、检查点原始字节及回放。规则已在指令中明确给出。这是小规模模拟场景测试，不能推算生产环境的成功率、成本或模型排名。离线复核只验证记录之间的一致性。

更多适配器、使用方法与开发测试见 [English README](README.md)。项目采用 [MIT 许可](LICENSE)。
