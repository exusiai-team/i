# IB2/live —— 实盘开发与提交规矩

本目录放 IB 实盘下单和手动策略的代码，以及实盘相关文档。规矩只有一句：**main 只进 PR，`i-live` 只跑 tag。**
实盘跑的永远是审过、能复现的版本。

## 一、目录约定

策略和执行端分开：策略是插件，只说"看哪些合约、何时出单、出什么单"；执行端统一用 NautilusTrader（2.0，IB 适配层），
负责取链、订阅报价、dry 打印、下单、跟价、撤单。两边只通过 `core/plugin.py` 的约定说话，**策略不 import Nautilus / IB**（有单测守着）。

```
IB2/live/
  core/plugin.py  # 唯一约定：Contract（与券商无关的合约）、Job（何时出单、挂到何时）、Order（腿、张数、限价函数、dry 打印）、Plugin 基类
  strategies/     # 策略插件，只依赖 core、signal、journal、console 与 common；插件之间不互相 import
    common.py     #   插件共用的小工具：命令行合约写法、看价单（ramp_order）
    iwmw.py       #   IWMW：门槛、按现价要链、出目标单
    pair.py       #   任意两个标的看价（只许 dry）：周末用 BTC / ETH 自检网关行情与 dry 打印
    drill.py      #   周末演练（只许 dry）：单腿、按现价选腿、错开多单、不开、过时、缺链、假合约，组合成一个插件，跑完自判 PASS / FAIL
  signal/         # 纯函数：输入行情与账户，输出目标单（行权价、张数、限价、挂单跟价）；可单测
    iwmw.py       #   IWMW 系开仓信号，机制函数直接 import scripts/plugin/weekday.py
    inputs.py     #   日线门槛输入（yfinance，与回测同源）与休市日历（ThetaData ref/calendar）
  broker/         # 执行端，唯一碰 Nautilus / IB 的地方；只依赖 core、journal 与 console
    executor.py   #   通用 Nautilus Strategy：按插件的 Job / Order 跑，没有任何策略逻辑
    board.py      #   dry 报价面板的排版（纯格式化）
    naulog.py     #   Nautilus 日志改写：跟读 runs/nautilus-<日期>.log，error / warn 压成一行事件
    contracts.py  #   Contract ↔ IB 合约字典互译
    node.py       #   端口、账号、建 LiveNode；IB 适配层的实测结论写在文档串里；启动时读 .env
  .env            # IB_ACCOUNT / IB_LIVE，不入库（模板 .env.example）
  journal.py      # 决策与订单流水 runs/<美东日期>.jsonl（含"今天下过没有"）；启动对账由 Nautilus 做
  console.py      # 终端输出（rich）：事件行、挂单期底部面板、结果表
  main.py         # 唯一入口：uv run python -m live.main --strategy <插件> --mode dry|paper|live（默认 dry，不下单）；
                  #   launch() 是唯一装配节点的地方，跑完返回插件 finish() 给的退出码
  tests/          # 单测（链快照用真实报价，snapshot.py）：signal、插件、报价行、分层守门（test_layers.py）、
                  #   本机有 10-30 实盘流水时逐笔重放 IWMW：uv run python -m pytest live/tests
  PERFORMANCE.md  # 开仓链路的耗时与提速
  runs/           # 运行日志与流水，不入库
```

加新策略：在 `strategies/` 写一个 `Plugin` 子类（`jobs` / `chain` / `decide`，参数用 `add_args` / `from_args`），
在 `main.py` 的 `STRATEGIES` 登记名字。执行端不用改。几个插件共用的东西放 `strategies/common.py`；
分层（core / signal 不依赖别人，strategies 不碰 broker 和 Nautilus、插件不互相 import，broker 不碰 strategies / signal）由 `tests/test_layers.py` 守着。

## 二、与回测的关系

现阶段实盘管线和回测管线不统一，允许分开写，但要守三条：

1. **复制要注明来源**：需要的回测函数先复制过来，在注释里写清来源文件和 commit，例如
   `# copied from IB2/strategy/iwmw.py@e756b83`，等两边统一时可以按这条线索一一替换回去。
2. **决策留档**：每次实盘决策都记下输入（行情快照、RV、门槛）和输出（目标仓位），回测成熟后逐条重放，算出两边差多少。
3. **单向依赖**：`live/` 可以 import 回测代码，回测代码不能 import `live/`。

## 三、运行模式

| 模式 | 端口 | 行为 | 启用方式 |
|---|---|---|---|
| `dry` | 4002（`--gateway live` 改 4001） | 取行情与持仓、出目标单，挂单期内实时打印理想挂单价，不下单（手动下单照着挂） | 默认 |
| `paper` | 4002 | 模拟账户下单 | `--mode paper` |
| `live` | 4001 | 真实下单 | `--mode live` **且** 环境变量 `IB_LIVE=1`，缺一个都拒绝 |

账号和密码不进仓库：账号写在 `live/.env`（已 gitignore，模板 `live/.env.example`），`broker/node.py` 启动时自动读；终端里已设的同名变量优先。

### 启动命令

一律在 `IB2/` 目录用 `uv run` 跑（用仓库根的 `.venv`，不用另建项目）。先开好 IB Gateway（paper 4002 / live 4001）。`live/.env` 默认已填当前模拟账户：

```ini
IB_ACCOUNT=DUM614343  # 模拟账户：连 paper 网关（4002）时用；dry 也要（启动对账取持仓）
IB_LIVE_ACCOUNT=      # 真账户 U…：连真账户会话（--gateway live、--mode live）时用
# IB_LIVE=1           # 只有 --mode live 才打开
```

常用：

```powershell
cd E:\GithubProject\i\IB2

# 下不下单只看 --mode：不写就是 dry（只打印、不下单）

# IWMW 手动下单看价（dry，交易日）
uv run python -m live.main                                                 # paper 网关：等到开仓时刻出目标单，挂单期内有变化就打印一行
uv run python -m live.main --gateway live                                  # 连真账户网关（4001），按真持仓定张数，仍不下单
uv run python -m live.main --stream iwm_fri2_d25_w2                        # 不看是星期几，20 秒后出（周末与休市日仍不开；挂单期照样 29 分钟）
uv run python -m live.main --qty 5 --every 2                               # 张数封顶 5、每 2 秒刷新

# 周末也能跑（dry，IB 的 PAXOS 加密货币 7×24；这两个插件只许 dry）
uv run python -m live.main --strategy drill                                # 演练 7 种情况，约 30 秒，跑完判 PASS / FAIL，任一 FAIL 退出码 1
uv run python -m live.main --strategy drill --secs 300                     # 每张单挂 5 分钟（--secs 任何插件都能用）
uv run python -m live.main --strategy pair                                 # 看价：BTC / ETH 60 秒
uv run python -m live.main --strategy pair --secs 1200                     # 看 20 分钟
uv run python -m live.main --strategy pair --legs ETH:CRYPTO:PAXOS LTC:CRYPTO:PAXOS --secs 120   # 换标的（符号:证券类型:交易所；股票只在交易日有价）

# 自动下单
uv run python -m live.main --mode paper                                    # paper 下单，挂单期内自动跟价
uv run python -m live.main --mode live                                     # 真实下单（.env 里要 IB_LIVE=1）
uv run python -m live.main --mode paper --stream iwm_fri2_d25_w2 --qty 1   # paper 试单：20 秒后按这条流开 1 组，挂 1 分钟
uv run python -m live.main --mode paper --stream iwm_fri2_d25_w2 --qty 1 --allow-repeat   # 当天再试一次
uv run python -m live.main --client-base 400                               # 和另一个进程同时开时错开 client_id

# 单测（不连网关）；改了执行端再跑一遍上面的 drill
uv run python -m pytest live/tests -q
```

当天没有该开的流就立即退出；有就等到开仓时刻（IWM 13:30 美东）出目标单。dry 打印到挂单期满（13:59 的下一分钟）自动停，
手动成交后可直接 Ctrl+C；paper / live 全部成交或挂单期满撤单后自动停。流水在 `runs/<美东日期>.jsonl`。

终端输出（`console.py` 用 rich 上屏，`broker/board.py` 排版，与策略无关）。不加颜色、无边框、纯空格分列，两种行：

**事件行**在上方滚动：`时刻  Job  kind  详情`，前三列定宽，可 `grep stagger-a` 看一张单的全过程。

```
13:30:00  iwm_fri2   open     到期 2026-11-06 卖 276P / 买 270P × 2 组…, until 13:59:00
13:59:00  iwm_fri2   close    1740 ticks, 1740 priced, lim -1.36..-1.28, last -1.28
```

**挂单期面板**固定在屏幕底部原地刷新，全部期满即消失、不留在滚动记录里：

```
JOB        LEFT  QTY  LEG                   BID     ASK     LIM  POS  NOTE
iwm_fri2  14:48  x12  combo               -0.71   -0.66   -0.67  60%  x 12 = credit $804
                  -1  IWM 2026-11-03 276P  0.82    0.86
                  +1  IWM 2026-11-03 270P  0.15    0.16
```

- 每张单一行 `combo`，下面每条腿一行。`QTY`：combo 行是组数，腿行是每组里这条腿的比例（`-` 卖、`+` 买，`+3` = 买 3 份）。
- `combo` 由各腿按比例合成（ask = 买进组合要付的：买腿取 ask、卖腿取 bid），单腿买 1 份时写 `-`；
  `LIM` 理想限价，就是 IB 下单框里填的组合净价（负数 = 收钱）；`POS` = LIM 在组合中间价 0% 到组合 ask 100% 之间走到哪了；
  `NOTE` 是插件的备注（IWMW：全部成交的张数与总额，夹在权利金底线上标 `FLOOR`），没有备注就没有这列。超过 5 秒没更新的腿显示成暗色。
- 单子开始打一条 `open`，期满打一条 `close` 小结（块数、理想价区间、末价），小结同样写进流水（kind = dry）。
- **输出重定向到文件时**不刷新面板，改为每次有变化逐单写一行 `tick`（与事件行同一套列，末尾带各腿报价）：
  `13:45:12  iwm_fri2   tick     14:48      -0.71      -0.66      -0.67   60%  -1 IWM 2026-11-03 276P 0.82/0.86  +1 IWM 2026-11-03 270P 0.15/0.16`

IWMW 的理想价与 paper / live 的自动跟价同一条（`iwmw.work_limit`）：k 随挂单期从 0（中间价）走到 0.5 再到 0.75，
收的权利金不低于下单时对手价的 0.85 倍。

看价连 paper 还是真账户，**行权价和挂单价都一样**：同一份 IB 行情、同一条算法；只有**张数**不同（要扣掉各自账上持仓占的在场亏损与尾部预算）。

**真账户网关开着时要用 `--gateway live` 看价，不能连 paper**：paper 的行情借的是真账户的订阅，
真账户网关（或手机等别的会话）登录着时 paper 收不到行情，日志报 `10197 No market data during competing live session`，
IWM 没报价、链取不到，到开仓时刻就跳过（2026-10-30 实测）。只开 paper 网关时照常连 paper 即可。

启动晚了也不要紧：IWM 报价没到会每秒重试预取直到开仓时刻，开仓时刻链还没到齐会再等最多 60 秒。

### 常见日志

终端上只有本程序的事件行 `时刻  Job  kind  详情`（流水的人话回显，全精度原文在 `runs/<日期>.jsonl`）和底部的挂单期面板。
Nautilus 不直接写终端：INFO 起全量写 `runs/nautilus-<日期>.log`，`broker/naulog.py` 跟读这个文件，把 error（paper / live 再加 warn）
压成 Job 列为 `-` 的事件行：认得的 IB 代码换成一句话，同一批的多个合约合并进括号，60 秒内重复的不再打。例如

```
02:10:21  -          error    10197 真账户在别处登录，paper 没行情：退出别处的会话，或 --gateway live（BTC.USD LTC.USD ETH.USD）
```

| 事件行里的代码 | 意思 |
|---|---|
| `10197` | 真账户在别处登录、paper 没行情，见上；退出别处会话或改连真账户网关 |
| `326` | client_id 被另一个进程占着，换 `--client-base` |
| `502 / 504` | 连不上网关：IB Gateway 没开或端口不对 |
| `1100 / 1101 / 1102` | 网关与 IB 服务器断线 / 重连 |
| `2100` | 另一个客户端接管了账户推送，无害（warn，只在 paper / live） |
| `2103 / 2104 / 2119` | 行情农场断开 / 恢复 / 连接中，无害；断开时报价会晚到（warn） |
| `Residual Position(...)` | 收工时账上还有持仓（Nautilus 只是列出来），无害（warn） |

参数写错时只打一行 `error: …`，全部参数用 `--strategy <名字> --help` 看。
| `unrecognized IB Gateway timezone` | 网关报的 Windows 时区名没登记，在 `broker/node.py` 的 `IBAPI_TIMEZONE_ALIASES` 里加一条（分号隔开） |

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--strategy` | `iwmw` | 插件：`iwmw`、`pair`（只许 dry：`--legs`）、`drill`（只许 dry：`--cases`） |
| `--secs` | 插件自己的 | 任何插件都能用：每个 Job 的挂单期 = 真正出单起这么多秒（开仓时刻报价没到齐、晚出了也照样给满）。dry 就是显示时长；paper / live 到点撤掉未成交部分 |
| `--mode` | `dry` | `dry` / `paper` / `live`，见上表 |
| `--gateway` | `paper` | 只用于 dry：`paper`（4002）、`live`（真账户网关 4001）；都不下单 |
| 下面五个是 `iwmw` 插件的 | | |
| `--variant` | `IWMWG60` | 档位，取 `strategy/iwmw.py` 的 `VARIANTS`（只支持只做 IWM 的档） |
| `--equity` | `spec.CAPITAL`（$25k） | 定仓用的权益 |
| `--stream` | — | 只走这条流、不看星期几；不给 `--at` 就 20 秒后开仓。paper / live 只挂 1 分钟，dry 照样整段挂单期 |
| `--at` | — | 今天的开仓时刻改成这个美东时刻（`HH:MM:SS`）；dry 的挂单期整段顺延 |
| `--qty` | — | 张数上限（不给 = 按策略定仓） |
| `--allow-repeat` | 关 | 只用于 paper：不查当天是否已下过该流 |
| `--every` | `1` | dry 打印理想挂单价的间隔（秒） |
| `--client-base` | `300` | IB client_id 基数（行情 +1、执行 +2、启动前列组合单 +3 / +4）；同时开两个进程时错开 |

环境变量（写在 `live/.env`）：`IB_ACCOUNT`（模拟账户 `DU…`，连 4002 必填）、`IB_LIVE_ACCOUNT`（真账户 `U…`，连 4001 必填）、
`IB_LIVE=1`（`--mode live` 必填）。

IWMWG60 只有两条流：`iwm_mon1_d25_w2`（周一开、次日到期）、`iwm_fri2_d25_w2`（周五开、下周二到期）；别的档以 `strategy/iwmw.py` 里该档 `weights` 的键为准。

## 四、提交规矩

| 内容 | 怎么进 main |
|---|---|
| 实盘代码（broker / risk / signal / manual） | 短分支 → PR → squash 进 main → 打 tag `live-YYYY-MM-DD` → `i-live` 切到该 tag |
| 盘中紧急修复 | 在 `i-live` 里从当前 tag 开 `hotfix/<slug>`，修好先本地切过去跑，同时开 PR；事后 squash 进 main 并打新 tag |
| 复盘、操作手册 | 攒成 PR 进 main 本目录，不留在分支上 |
| 日志、订单流水、成交回报 | 机器生成，一律 gitignore |

不做的事：

- 不在 main 上直接 commit，也不在 `i-live` 里改 main。
- 不开 `live/...` 这类长期分支，实盘版本用 tag 表示。
- 不在 `i-live` 里跑没打 tag 的提交（hotfix 是唯一例外，而且必须当天补上 PR）。

## 五、发布流程

```
# 开发：主仓库 E:\GithubProject\i，按 issue 开短分支、提 PR、squash 进 main
git tag live-2026-11-03 && git push origin live-2026-11-03

# 第一次部署
git worktree add ../i-live live-2026-11-03
# 升级
git -C ../i-live fetch --tags && git -C ../i-live checkout live-2026-11-10
```

上线前的检查清单：

1. 同一天的行情分别喂给 `signal` 和回测，张数、行权价一致（或差异在留档里有解释）。
2. 在 paper 账户上走通“查保证金 → 下单 → 撤单”。
3. journal 和 IB 持仓对账一致。
4. `IB2/test` 全部通过。
