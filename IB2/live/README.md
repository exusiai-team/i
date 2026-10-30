# IB2/live —— 实盘开发与提交规矩

本目录放 IB 实盘下单和手动策略的代码，以及实盘相关文档。规矩只有一句：**main 只进 PR，`i-live` 只跑 tag。**
实盘跑的永远是审过、能复现的版本。

## 一、目录约定

实盘框架统一用 NautilusTrader（2.0，IB 适配层），不另写 broker 层；IB 适配层的实测结论写在 `config.py` 的文档串里。

```
IB2/live/
  signal/       # 纯函数，不碰 Nautilus：输入行情与账户，输出目标单（行权价、张数、限价、挂单跟价）；可单测
    iwmw.py     #   IWMW 系开仓信号，机制函数直接 import scripts/plugin/weekday.py
    inputs.py   #   日线门槛输入（yfinance，与回测同源）与休市日历（ThetaData ref/calendar）
  strategies/   # Nautilus Strategy：取链、取报价、下 BAG 单、跟价、撤单；dry 只打印理想挂单价
  config.py     # 运行模式、端口、IB 客户端配置、建 LiveNode；启动时读 .env
  .env          # IB_ACCOUNT / IB_LIVE，不入库（模板 .env.example）
  journal.py    # 决策与订单流水 runs/<美东日期>.jsonl；启动对账由 Nautilus 做
  run.py        # 唯一入口：uv run python -m live.run --mode dry|paper|live
  tests/        # signal 的单测（链快照用真实报价）：uv run python -m pytest live/tests
  PERFORMANCE.md  # 开仓链路的耗时与提速
  runs/         # 运行日志与流水，不入库
```

## 二、与回测的关系

现阶段实盘管线和回测管线不统一，允许分开写，但要守三条：

1. **复制要注明来源**：需要的回测函数先复制过来，在注释里写清来源文件和 commit，例如
   `# copied from IB2/strategy/iwmw.py@e756b83`，等两边统一时可以按这条线索一一替换回去。
2. **决策留档**：每次实盘决策都记下输入（行情快照、RV、门槛）和输出（目标仓位），回测成熟后逐条重放，算出两边差多少。
3. **单向依赖**：`live/` 可以 import 回测代码，回测代码不能 import `live/`。

## 三、运行模式

| 模式 | 端口 | 行为 | 启用方式 |
|---|---|---|---|
| `dry` | 4002（`--gateway live` 4001、`tws` 7496） | 取行情与持仓、出目标单，挂单期内实时打印理想挂单价，不下单（手动下单照着挂） | 默认 |
| `paper` | 4002 | 模拟账户下单 | `--mode paper` |
| `live` | 4001 | 真实下单 | `--mode live` **且** 环境变量 `IB_LIVE=1`，缺一个都拒绝 |

账号和密码不进仓库：账号写在 `live/.env`（已 gitignore，模板 `live/.env.example`），`config.py` 启动时自动读；终端里已设的同名变量优先。

### 启动命令

一律在 `IB2/` 目录用 `uv run` 跑（用仓库根的 `.venv`，不用另建项目）。先开好 IB Gateway（paper 4002 / live 4001）或 TWS。`live/.env` 默认已填当前模拟账户：

```ini
IB_ACCOUNT=DUM614343  # 模拟账户：连 paper 网关（4002）时用；dry 也要（启动对账取持仓）
IB_LIVE_ACCOUNT=      # 真账户 U…：连真账户会话（--gateway live / tws、--mode live）时用
# IB_LIVE=1           # 只有 --mode live 才打开
```

常用：

```powershell
cd E:\GithubProject\i\IB2

# 手动下单看价（dry：只打印理想挂单价，不下单）
uv run python -m live.run                                                 # paper 网关：等到开仓时刻出目标单，挂单期内有变化就打印一行
uv run python -m live.run --gateway tws                                   # 连你正在手动下单的真账户 TWS（7496），按真持仓定张数，仍不下单
uv run python -m live.run --gateway live                                  # 同上，连真账户 IB Gateway（4001）
uv run python -m live.run --stream iwm_fri2_d25_w2                        # 不看星期几，20 秒后出（试看，挂单期照样 29 分钟）
uv run python -m live.run --qty 5 --every 2                               # 张数封顶 5、每 2 秒刷新

# 自动下单
uv run python -m live.run --mode paper                                    # paper 下单，挂单期内自动跟价
uv run python -m live.run --mode live                                     # 真实下单（.env 里要 IB_LIVE=1）
uv run python -m live.run --mode paper --stream iwm_fri2_d25_w2 --qty 1   # paper 试单：20 秒后按这条流开 1 组，挂 1 分钟
uv run python -m live.run --mode paper --stream iwm_fri2_d25_w2 --qty 1 --allow-repeat   # 当天再试一次
uv run python -m live.run --client-base 400                               # 和另一个进程同时开时错开 client_id

# 单测
uv run python -m pytest live/tests -q
```

当天没有该开的流就立即退出；有就等到开仓时刻（IWM 13:30 美东）出目标单。dry 打印到挂单期满（13:59 的下一分钟）自动停，
手动成交后可直接 Ctrl+C；paper / live 全部成交或挂单期满撤单后自动停。流水在 `runs/<美东日期>.jsonl`。

dry 每行的样子（两腿报价或理想价变了才打）：

```
13:45:12  卖 276P 0.82/0.86  买 270P 0.15/0.16  | 对手 -0.66  中间 -0.685  k 0.50  → 挂 -0.67（收 0.67）× 12
```

理想价与 paper / live 的自动跟价同一条（`iwmw.work_limit`）：k 随挂单期从 0（中间价）走到 0.5 再到 0.75，
收的权利金不低于下单时对手价的 0.85 倍。

看价连 paper 还是真账户，**行权价和挂单价都一样**：同一份 IB 行情、同一条算法；只有**张数**不同（要扣掉各自账上持仓占的在场亏损与尾部预算）。

**给真账户手动下单时要连真账户的会话（`--gateway tws` / `live`），不能连 paper 看价**：paper 的行情借的是真账户的订阅，
真账户在别处（TWS、手机）登录时 paper 收不到行情，日志报 `10197 No market data during competing live session`，
IWM 没报价、链取不到，到开仓时刻就跳过（2026-10-30 实测）。连 TWS 前在 TWS 里打开 API：
Global Configuration → API → Settings → Enable ActiveX and Socket Clients，端口 7496。

启动晚了也不要紧：IWM 报价没到会每秒重试预取直到开仓时刻，开仓时刻链还没到齐会再等最多 60 秒。

### 常见日志

| 日志 | 意思 |
|---|---|
| `10197 No market data during competing live session` | 真账户在别处登录、paper 没行情，见上；改连真账户会话 |
| `2100 API client has been unsubscribed from account data` | 另一个客户端接管了账户推送，无害 |
| `2103 / 2104 / 2119 Market data farm ...` | 行情农场断开 / 恢复 / 连接中，无害；断开时报价会晚到 |
| `Residual Position(...)` | 收工时账上还有持仓（Nautilus 只是列出来），无害 |
| `unrecognized IB Gateway timezone` | 网关报的 Windows 时区名没登记，在 `config.py` 的 `IBAPI_TIMEZONE_ALIASES` 里加一条（分号隔开） |

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--mode` | `dry` | `dry` / `paper` / `live`，见上表 |
| `--gateway` | `paper` | 只用于 dry：`paper`（4002）、`live`（真账户 IB Gateway 4001）、`tws`（真账户 TWS 7496）；都不下单 |
| `--variant` | `IWMWG60` | 档位，取 `strategy/iwmw.py` 的 `VARIANTS`（只支持只做 IWM 的档） |
| `--equity` | `spec.CAPITAL`（$25k） | 定仓用的权益 |
| `--stream` | — | 只走这条流、不看星期几；不给 `--at` 就 20 秒后开仓。paper / live 只挂 1 分钟，dry 照样整段挂单期 |
| `--at` | — | 今天的开仓时刻改成这个美东时刻（`HH:MM:SS`）；dry 的挂单期整段顺延 |
| `--qty` | — | 张数上限（不给 = 按策略定仓） |
| `--allow-repeat` | 关 | 只用于 paper：不查当天是否已下过该流 |
| `--every` | `1` | dry 打印理想挂单价的间隔（秒） |
| `--client-base` | `300` | IB client_id 基数（行情 +1、执行 +2、启动前列组合单 +3 / +4）；同时开两个进程时错开 |

环境变量（写在 `live/.env`）：`IB_ACCOUNT`（模拟账户 `DU…`，连 4002 必填）、`IB_LIVE_ACCOUNT`（真账户 `U…`，连 4001 / 7496 必填）、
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
