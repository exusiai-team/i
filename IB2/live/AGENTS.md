# IB2/live —— 给改代码的 agent

怎么跑、报错对照、发布规矩见 [README.md](README.md)。改 `broker/` 或 `signal/` 前读 [PERFORMANCE.md](PERFORMANCE.md)：关键路径预算、rc8 / IB 的坑与盘中规矩。

## 分层

策略是插件，只说"看哪些合约、何时出单、出什么单"；执行端负责取链、订阅报价、dry 打印、下单、跟价、撤单。
两边只经 `core/plugin.py` 说话，调用顺序在它的文档串里；`tests/test_layers.py` 按 import 守住分层。

| 层 | 职责 | 可以 import |
|---|---|---|
| `core/` | 约定：Contract、Job、Order、Plugin | 无 |
| `signal/` | 纯函数：选腿、定张数、限价与跟价、日线门槛 | 无（可以 import 回测代码） |
| `strategies/` | 插件；插件之间共用的只放 `common.py` | core、signal、journal、console |
| `broker/` | 执行端，唯一碰 Nautilus / IB 的层 | core、journal、console |

加新策略：在 `strategies/` 写 `Plugin` 子类，在 `main.py` 的 `STRATEGIES` 登记，执行端不动。

## 与回测的关系

1. 从回测复制的函数，在注释里写来源文件和 commit，如 `# copied from IB2/strategy/iwmw.py@e756b83`。
2. 每次决策都把输入和输出写进流水，回测成熟后逐条重放对差异。
3. 依赖单向：`live/` 可以 import 回测代码，回测代码只 import 回测代码。

## 验证

- 改执行端：在 `test_executor.py` 加用例，`tests/fakes.py` 的假 clock / cache 不连网关走完一个 Job。
- 加、改命令行参数：同步 README 和 `main.py` 文档串里的命令，`test_docs.py` 会逐条解析。
- 网关开着：`--doctor` 全 ok 后跑 `--strategy drill`（判 PASS / FAIL）或 `--strategy pair`（看价）。
- 网关没开（`--doctor` 报 FAIL）：网关上的行为照实报"未在网关上验证"，把要跑的命令交给用户。
- 写进文档或 commit 的报错原因附证据：日志原文，或 TRACE 里的 IB 消息号。临时绕过的开关写明理由和移除条件。

## 终端输出

全部在 `console.py` 与 `broker/board.py`，格式由 `test_board.py` 定，改格式先改它。纯 ASCII、无颜色无边框；时刻、Job、kind 三列定宽，
数字列右对齐；面板逐腿列出标的（期权写到期日和行权价）；报错只占一行，全文进日志。
