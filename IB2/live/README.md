# IB2/live —— IB 实盘

策略是插件，只说"看哪些合约、何时出单、出什么单"；执行端（NautilusTrader + IB）负责取链、订阅报价、dry 打印、下单、跟价、撤单。
两边只通过 `core/plugin.py` 说话，调用顺序写在它的文档串里。规矩：**main 只进 PR，`i-live` 只跑 tag。**

## 一、目录

```
core/plugin.py   约定：Contract、Job（何时出单、挂到何时）、Order（腿、组数、限价函数）、Plugin 基类
strategies/      插件：iwmw（IWMW 开仓）、pair（两标的看价，只许 dry）、drill（周末演练，只许 dry）；common.py 共用小工具
signal/          纯函数：iwmw.py 选腿、定张数、限价与跟价；inputs.py 日线门槛输入与休市日历
broker/          执行端，唯一碰 Nautilus / IB 的地方：executor（通用 Strategy）、node（连网关）、contracts、board、naulog
journal.py       流水 runs/<美东日期>.jsonl
console.py       终端输出（rich）
main.py          唯一入口
tests/           单测，tests/test_layers.py 守分层
```

加新策略：在 `strategies/` 写 `Plugin` 子类，在 `main.py` 的 `STRATEGIES` 登记，执行端不用改。

## 二、与回测的关系

1. 从回测复制的函数，在注释里写来源文件和 commit，如 `# copied from IB2/strategy/iwmw.py@e756b83`。
2. 每次决策都把输入和输出写进流水，回测成熟后逐条重放对差异。
3. `live/` 可以 import 回测代码，反过来不行。

## 三、运行

在 `IB2/` 目录跑，先开 IB Gateway（paper 4002 / 真账户 4001）。账号写在 `live/.env`（模板 `.env.example`，不入库）：
`IB_ACCOUNT`（模拟 `DU…`）、`IB_LIVE_ACCOUNT`（真账户 `U…`）、`IB_LIVE=1`（只有 `--mode live` 才要）。

| `--mode` | 端口 | 行为 |
|---|---|---|
| `dry`（默认） | 4002，`--gateway live` 改 4001 | 出目标单，挂单期内实时显示理想挂单价，不下单 |
| `paper` | 4002 | 模拟账户下单、跟价、到期撤单 |
| `live` | 4001 | 真实下单；还要 `IB_LIVE=1` |

```powershell
uv run python -m live.main --doctor                        # 先自检：账号、网关端口、时区别名、残留挂单，一项一行
uv run python -m live.main                                 # IWMW dry：当天该开就等到 13:30 美东出单
uv run python -m live.main --gateway live                  # 连真账户网关看价，仍不下单
uv run python -m live.main --mode paper --stream iwm_fri2_d25_w2 --qty 1   # paper 试单：20 秒后开 1 组
uv run python -m live.main --strategy drill                # 周末演练，任一 FAIL 退出码 1
uv run python -m live.main --strategy pair --secs 300      # BTC / ETH 看价 5 分钟
uv run python -m pytest live/tests -q                      # 单测，不连网关
```

全部参数：`uv run python -m live.main --strategy <名字> --help`。

IWMW 一天的流程：启动时按前一交易日日线判门槛 → 开仓前 2 分钟按 IWM 现价取到期 E 的链 →
13:30 按快照选腿、定张数（权重、在场亏损、尾部预算三道上限，扣掉账上持仓）→ 挂单到 13:59 的下一分钟。
限价从中间价逐步让向对手价，收的权利金不低于下单时对手价的 0.85 倍（`signal/iwmw.work_limit`，dry 显示和真单跟价同一条）。
paper / live 同一天同名 Job 只下一次（看流水里有没有 submit，`--allow-repeat` 例外）。

Nautilus 不写终端，日志全量在 `runs/nautilus-<日期>.log`，终端只显示压过的 error / warn 一行事件。

常见报错（先跑 `--doctor`；版本相关的坑与原因见 [PERFORMANCE.md](PERFORMANCE.md) 五）：

| 现象 | 原因 | 怎么办 |
|---|---|---|
| dry 不出报价，日志有 10197 | 真账户网关或手机登录着，paper 的行情被停 | `--gateway live` 看价 |
| 326 | client_id 被另一个还连着的进程占了 | 关掉它，或换 `--client-base` |
| `unrecognized IB Gateway timezone "…"` | 网关报的 Windows 时区名没登记 | 加进 `broker/node.py` 的 `IBAPI_TIMEZONE_ALIASES`，分号隔开 |
| 启动对账失败、没有原因 | 当天有 rc8 没加载的价差合约 | 开 TRACE 看最后收到的 IB 消息号，见 PERFORMANCE.md 五 |
| 进程退出后 IB 上还挂着单 | 进程被杀，DAY 单要到收盘才失效 | `--doctor` 列出残留单，用同一个 client_id 连上去撤 |

没有网关（周末、网关没开）时，改了代码只跑 `uv run python -m pytest live/tests -q`：`test_executor.py` 用 `tests/fakes.py` 的假 clock / cache
走完 dry 与 paper 的一个 Job，`test_board.py` 核对面板与事件行的列。网关上的行为（报价、下单回报）测不了，照实说没验证，不反复探端口。

终端输出全在 `console.py` 与 `broker/board.py`，`test_board.py` 守住格式：纯 ASCII，不加颜色和边框；时刻、Job、kind 三列定宽，数字列右对齐；
面板逐腿列出标的（期权写到期日和行权价）；报错只占一行，全文进日志。

## 四、提交与发布

- 实盘代码：短分支 → PR → squash 进 main → 打 tag `live-YYYY-MM-DD` → `i-live` 切到该 tag。
- 盘中紧急修复：在 `i-live` 从当前 tag 开 `hotfix/<slug>`，先本地跑，同时开 PR，事后 squash 进 main 并打新 tag。
- 不在 main 直接 commit，不开长期分支，`i-live` 不跑没打 tag 的提交（hotfix 除外，当天补 PR）。
- 日志、流水、成交回报一律不入库。

```
git tag live-2026-11-03 && git push origin live-2026-11-03
git worktree add ../i-live live-2026-11-03                                        # 第一次部署
git -C ../i-live fetch --tags && git -C ../i-live checkout live-2026-11-10        # 升级
```

上线前：同一天行情喂给 signal 和回测，张数、行权价一致；paper 上走通下单 → 撤单；流水与 IB 持仓对账一致；`IB2/test` 全过。
