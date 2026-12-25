# IB2/scripts：统一回测框架与评估流水线

规矩（口径、成交、到期、怎么判）写在 [IB2/AGENTS.md](../AGENTS.md)，结果在 [IB2/RESULT.md](../RESULT.md)。本文只讲代码怎么用、怎么写新策略。

```
IB2/strategy/<策略>.py ──调用──▶ engine/（模拟券商）──▶ Result（逐日净值 + 成交明细 + 事件）──▶ evaluate/（硬规矩 + 亮点）──▶ results.csv → RESULT.md 总览
```

## 命令（在 `IB2/` 下）

| 命令 | 做什么 |
|---|---|
| `python -m scripts build VS15` | 建该策略要的缓存（分钟快照，按 (标的, 时刻, 月) 存 `scripts/_cache/minute/`，时刻有重叠的策略共用；已过滤的 EOD 链，存 `scripts/_cache/eod/`；按原始文件内容判断失效：内容变了自动重建，只改修改时间（HF 下载、同步）不重建；首次全段每个标的约 7–18 s，QQQW 冷跑约 40 s） |
| `python -m scripts run VS15 [--window IS] [--capital 1000000]` | 跑一次回测，结果存 `scripts/_cache/results/`，打印指标、各流成交与事件 |
| `python -m scripts evaluate VS15 --vs VS1 [--status 默认] [--register --issue 链接 [--note 说明]]` | 新方案对对照：跑 FULL / IS / OOS 与 $1M，先判硬规矩、再逐条点名亮点；写 `scripts/results.csv`、重写 RESULT.md 总览；`--register` 登记 `IB2/trials.csv`（要给 issue 链接；说明默认"新 对 对照"） |
| `python -m scripts exclude IWM RUTW` | 数据剔除名单里管到这些标的的条目数，以及本机还缺哪些补回文件 |
| `python -m scripts result` | 只按 `results.csv` 重写 RESULT.md 总览 |
| `python -m scripts bitcheck --base HEAD --only IWMWG60 VS15 SOXLF QQQW [--workers 4]` | 逐位核对（AGENTS 七.1，默认只给代表档；不加 `--only` 的全量要经用户同意）：两边都有的所选变体 × (FULL, OOS, $1M) 的三张表与 base 相同。摘要按代码内容 + data 指纹缓存在 `scripts/_cache/bitcheck/`，没变的树不重跑；有差异时把差异变体两边重跑、存到 `_cache/bitcheck/diff/` 并打印每张表第一处不同的行。退出码 0 = 全相同 |
| `python -m unittest discover -s scripts/tests -t .` | 全部单测 |

## 目录

| 位置 | 内容 |
|---|---|
| `spec.py` | 口径常量（窗口、本金、费用、乘数、在场上限、指标约定、同跌情景、抽样参数），唯一定义处 |
| `engine/contract.py` | `OptionContract`、`Leg`、`Order`（市价 / 限价，组合净价买为正；限价可要求穿价 / 连续几分钟确认）、到期内在价值、每组最大亏损 |
| `engine/fill.py` | 成交规则：市价按对手价；限价下单即可成交按对手价，否则真实报价触及才按限价成交 |
| `engine/account.py` | `Book`：现金、持仓、盯市、在场上限、整组 / 部分腿平仓、到期现金交割、成交明细 |
| `engine/market.py` | 只读数据（交易日、日线、EOD 链、分钟快照与路径）；`MarketView(now)` 不许看未来 |
| `engine/exclude.py` | 数据剔除名单：`market.py` 读期权数据时跳过名单里的部分，补回的改读另存文件（见下「数据剔除名单」） |
| `engine/backtest.py` | `backtest(strategy, market, capital, window)`；策略经 `Broker` 下单（`bt.submit` / `bt.close` / `bt.view` / `bt.book` / `bt.prev_equity`） |
| `engine/result.py` | `Result`（equity / trades / events / meta），Parquet 存取 |
| `plugin/base.py` | 策略插件协议 |
| `plugin/registry.py` | 按名字取策略：自动发现 `IB2/strategy/*.py`，不用登记 |
| `plugin/greeks.py` | Black-76、IV、Δ、平价远期、在链上算远期（策略共用的工具） |
| `plugin/weekday.py` | 按星期几的 put 价差（IWM / SPY 周度期权）的机制：流的目录、`Tier`（比例、尾部上限、波动定仓、门槛）、`WeekdaySpreads` 插件 |
| `../strategy/<名字>.py` | 策略本身，一个策略一个文件。按星期几价差各系只给 `Tier` 参数：`iwmw.py`（IWMW / IWMWG60 默认档与跨标的 QQQW、SPYW 等）、`vs15.py`（VS15 / VS1 及 #41 各变体）、`vsc15.py`、`vc2.py`、`v.py`（V15 / V1 / V2）、`l.py`、`i.py`、`r.py`、`e1.py`、旧档 `c80g.py`、`b4g.py`（B4G / B4XG）、`planc.py`；另有 `soxl.py`（SOXLF / SOXLCW1，SOXL 21 天价差 + 周五快轮） |
| `evaluate/` | `metrics`（标准约定）、`stress`（同跌情景）、`robust`（去最好一笔 / 一周、逐年、集中度）、`stats`（配对抽样、DSR）、`gate`（硬规矩 + 亮点）、`trials`、`report` |
| `bitcheck.py` | 逐位核对工具（`python -m scripts bitcheck`）：导出 base 树、分组多进程回测、表摘要、按内容缓存、差异定位 |
| `live.py` | `plan(strategy, market, day, equity, positions)`：按历史数据演练某天会下的单 |
| `results.csv` | 用本框架评估过的策略，每个一行（RESULT.md 总览的来源） |

## 数据剔除名单

全量核查（#133）认定不能用的数据写在两张表里，框架读 EOD 链、分钟快照、分钟路径时自动生效，策略不用改：

| 表 | 内容 | 读数据时 |
|---|---|---|
| `data_exclude.csv` | 数据集、标的（`*` = 全部）、起止日期、时段、坏的是哪部分（`scope`）、原因；`level = note` 只是提醒 | 跳过那部分：整天、某一段时间、只是收盘 bid / ask、只是成交量，或只是某些到期 |
| `data_replace.csv` | 已补回并复查过的，以及补回文件的位置（相对 `data/`，即 HF bucket 的 `rebuilt/`、`refetched/`、`remapped/`） | 改读补回文件；**本机没有补回文件时按剔除处理，不会退回去读旧的坏数据** |

- 原始文件（`data/extra`）不改。补回一批、复查过，就把条目从第一张表挪到第二张表；名单一改，受影响的缓存自动重建，没有条目的标的和月份不受影响。
- 合股、分拆、特别分红当天，用带数字的代码（SQQQ1、BABA1 这类）能找回的只有调整前的旧合约：行权价没换算，和当天标的价对不上，当天新合约没有。所以这些天按剔除处理，`remapped/` 里的文件只能给调整前就持有的仓位估值。
- 断档时段里的分钟快照是空的，不会拿断档前的旧报价顶上；策略按"没有报价"处理（退回 EOD 或拒单）。
- 只有框架读这两张表。直接用 `thetadl.load_range` / `load_cached` 的脚本读到的仍是原始数据，要自己接 `exclude.clean(视图, 端点, 标的, 起, 止)`。
- `IB2_EXCLUDE=0` 关掉名单，只用来复现加名单以前的数字。

## 写一个新策略

```python
from datetime import time
from scripts import spec
from scripts.engine.contract import Leg, OptionContract, Order
from scripts.engine.market import Need
from scripts.plugin.base import Strategy

class MyStrategy(Strategy):
    fallback_eod = False                      # 下单时刻没有分钟报价时是否退回当天 EOD 盘口（会打标记）

    def __init__(self, variant="MY1"):        # 变体名 → 本档参数（VARIANTS 里定义）
        self.name = variant
        self.reset()

    def needs(self):                          # 要的数据：EOD 链最长到期天数、要预先缓存的分钟时刻；
        return {"SPY": Need(eod_max_dte=14, minutes=(time(15, 50),))}   # 另可给 raw_dte（原始文件的 dte）、extra=("volume",)

    def tickers(self):                        # 另要的日线
        return ("^VIX",)

    def times(self, day):                     # 当天几点被回调；spec.MARKET_CLOSE = 收盘后、用 EOD 盘口
        return (time(15, 50), spec.MARKET_CLOSE)

    def on_time(self, bt):
        ch = bt.view.minute_chain("SPY", time(15, 50))   # 只能看 bt.now 以前的数据
        ...
        bt.submit(Order(legs, qty, tag="my_stream"))     # 框架按真实报价成交、查在场上限
```

到期一律按标的到期日收盘价的内在价值现金交割；到期前要不要平、平哪条腿是策略的事（`bt.close(pid, legs=...)` 可只平部分腿）。
存成 `IB2/strategy/my.py`，文件末尾写 `STRATEGY = MyStrategy` 与 `VARIANTS = {"MY1": ..., "MY2": ...}`（同一策略的不同档，构造参数是变体名，第一个是默认），
框架自动发现，就能用 `python -m scripts run MY1`（或 `my`、`my:MY2`）、`evaluate MY1 --vs VS15`。完整的例子见 `strategy/soxl.py`；
按星期几价差再加一档只要写参数（`VARIANTS = {"X1": Tier(...)}`、继承 `WeekdaySpreads`），见 `strategy/vs15.py`。

策略代码怎么写才快（回调里不要在小表上反复 filter、当天不变的量 memo 等）见 [IB2/PERFORMANCE.md](../PERFORMANCE.md) 二。
