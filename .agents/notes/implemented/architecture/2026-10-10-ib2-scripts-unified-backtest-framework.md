# Agent Note: IB2/scripts 统一回测框架——口径常量化、策略做成插件，RESULT.md 的现行各档全部迁入并按真实报价重跑

Status: implemented

## Problem

到 2026-10-10，IB2 的规则、代码、结果都分散在多处（[#62](https://github.com/silverwolfxai/i/issues/62) 记录 1）。

- **文档**：推进流程、准入门槛、探索方向分散在 Claude memory、`sellput/README.md`、几篇 process 笔记里，已经出现互相矛盾的版本。
- **代码**：回测是 `sellput/explore/` 下几十个研究脚本串起来的旧链。
  - 窗口常量在 `sellput/explore/windows.py`，但不少脚本仍手写日期；
  - 准入要按顺序手工跑 `s15_lbasis.py` → `s26_spec.py`；
  - `trials.csv` 靠手工登记。
- **成交**：旧链按"中间价让 1/4 个价差"（slip 0.5）成交，这不是真实能成交的价格。

用户要的是：
- 两份总文档：推进规范与结果汇总；
- 窗口等口径用大写常量固定；
- 策略像插件一样保持灵活；
- 一条命令跑完准入流程；
- 所有现行策略迁进来。

## Decision

### 文档分工

| 信息 | 正本 |
|---|---|
| 推进规范（流程、口径、门槛、代码与目录规范） | `IB2/AGENTS.md` |
| 结果汇总（榜单、各档是什么、现行做法、已否方向） | `IB2/RESULT.md`，总览由脚本从 `scripts/results.csv` 生成 |
| 高负载代码规范 | `IB2/PERFORMANCE.md`（从 AGENTS 拆出，AGENTS 只留一行指向它） |
| 探索过程 | issue 评论，按"记录 N" |
| 归档 | issue 收尾时写一篇 `.agents/notes/` 笔记（本篇） |

Claude memory 只放个人偏好。

### 框架分层（`IB2/scripts/`，用法见 `scripts/README.md`）

- **`spec.py`**：口径常量的唯一定义处，策略与评估代码不许手写这些字面量。
  - 窗口 IS / OOS / FULL（取代旧链的 `windows.py`；FWD 段已删，见[删除 FWD 段](../process/2026-10-10-drop-fwd-segment.md)）；
  - 本金 $25k / $1M；
  - 佣金、乘数；
  - 在场上限 `MAX_INPLAY = 1.0`；
  - 指标约定、同跌情景。
- **`engine/`**：只管日期、数据、成交、到期、账户与产出格式。
  - **成交**：市价单按下单时刻的真实报价对手价（卖按 bid、买按 ask）；限价单只在真实报价触及时按限价成交；没有报价时按策略声明退回 EOD 盘口并打标记，否则拒单。框架没有 slip 参数。
  - **到期**：一律按标的到期日收盘价的内在价值现金交割（用户定：接近 IBKR、不做实物交割）。到期前要不要买回短腿是策略的事。
  - **`MarketView(now)`**：策略能看到的数据；读未来的数据抛 `FutureDataError`。
  - **`view.cached(key, fn)`**：只依赖行情的派生量按 (时刻, 键) 跨回测复用。
  - **`view.chain_arrays`**：给链的 numpy 视图。
- **`plugin/`**：几个策略共用的机制。
  - `base.Strategy` 协议：`needs()` / `tickers()` / `times(day)` / `on_time(bt)` / `reset()` / `fallback_eod`。
  - `registry`：自动发现 `IB2/strategy/*.py`。
  - `greeks`：定价、IV、平价远期。
  - `weekday`：按星期几的 put 价差，有流的目录 `STREAMS`、参数 `Tier`、插件 `WeekdaySpreads`。
- **`IB2/strategy/`**：一个策略一个 py 文件，同一策略的不同档用 `VARIANTS`。
  - 文件末尾给 `STRATEGY` 与 `VARIANTS`，变体名全局唯一；
  - 按星期几价差各档的文件只给 `Tier`。
- **`evaluate/`**：硬规矩加亮点。
  - 硬规矩 `gate.judge`：`gate.hard_rule`（年化更高，且回撤不更深或 Calmar 更高）成立，且领先最多、落后最多的各 10 天都换回（`robust.swap_top_days`）后仍成立（[探索复盘](../process/2026-10-12-exploration-path-hit-the-crux.md)）。
  - 亮点逐条点名：OOS、$1M、同跌、去掉最好一笔 / 一周、逐年、配对置信度与 DSR、集中度。
  - `python -m scripts evaluate X --vs Y` 写 `results.csv` 并重写 RESULT 总览；`--register` 登记 `IB2/trials.csv`。

### 数据层的契约

- `Need(eod_max_dte, minutes, raw_dte, extra)`：要多长到期的 EOD 链、要预先缓存哪些分钟时刻的整条链、读哪组原始文件的 dte、附加哪些原始列（如 `volume`）。
- 分钟快照按 (date, minute, expiration, strike, right) 排序落盘，文件名带 `SNAP_VERSION`。早先用 `group_by` 生成，行序随哈希变，同一份数据建两次缓存回测结果可能不同。
- 链表加载后是单块，`right` 列是 `Enum(["C", "P"])`；整列 numpy 只转一次，各链取视图。
- 日线只读 hive `yf_daily`（唯一的日线来源），经 `yfdata.daily` 按 `SPLITS` 把拆股前的价格还原成当时的真实成交价（SOXL 2021-03-02 1 拆 15）；`SPLITS` 定义在 `download/yfdata.py`，`market.SPLITS` 是它的再导出。数据布局见 [IB2 全部数据一个 hive 布局](2026-10-20-ib2-data-hive-single-entry.md)。

### 迁入时的 23 档怎么迁

| 档 | 文件 | 做法 |
|---|---|---|
| VS15 / VS1、VSC15、VC2、V、L、I、R、E1 | `vs15.py` `vsc15.py` `vc2.py` `v.py` `l.py` `i.py` `r.py` `e1.py` | 机制在 `plugin/weekday.py`，文件只给 `Tier`（比例、分级上限 c、波动定仓、平静放宽） |
| C80G、B4G / B4XG、计划 C | `c80g.py` `b4g.py` `planc.py` | 同一机制；`Tier` 加情景集 `scen`、按星期的上限 `caps`（不给 = 不设预算）、周五期限结构开关 `ts`；权重按旧链的连乘顺序算 |
| SOXLF（`spread.FINAL`）、SOXLCW1（C + W1） | `soxl.py` | 独立实现：现货 Black-Scholes 的 Δ（r = 0.04），21 天档 / 下周档，流动性过滤，VRP 门槛，拆股前不开 |

执行口径统一按 L：IWM 流 13:30、SPY 流 15:50 用当时的链选腿；同一天按开仓时刻先后抢在场额度与尾部预算；RUTW 补 IWM 挂牌前的缺口。

### 验证纪律

- **改框架或 plugin 后**：用 `python -m scripts bitcheck --base <改前> --only <代表档…>` 核对所选变体 × (FULL, OOS, $1M) 的 equity / trades / events 与改前逐表相同；全量（全部变体）要先经用户同意（AGENTS 七.1）。
- **性能改写**：另报改前改后的耗时与峰值 RSS；旧代码在 `IB2/temp/` 的 worktree 上用同一份缓存跑。
- 这两条写在 AGENTS 七与 PERFORMANCE 二。

## 核对结果

- **机制抽取**：17 档 × 3 遍共 51 份结果，与抽取前的实现（f0759a4）逐位相同。
- **旧档参数**：权重、情景、上限与旧链 `opt/strategy.py` 的 `TIERS` / `TAIL_CAP` 逐位相同。
- **SOXL 两档**：与旧链 `l_long` 账本逐笔对照，两边都开仓的日子，到期与两腿行权价 108/108（SOXLF）、214/214（SOXLCW1）相同。
  - 旧链 RESULT 数字依赖一份旧 pickle 里的 iv_atm：到期并列时 polars 排序不稳定，随机取。
  - 新实现按"到期短的、行权价低的"确定地取。
- **设计笔记**：逐篇读了各档的设计笔记，规则与参数一致。执行口径有 3 处差别，写在 `plugin/weekday.py` 与 `strategy/planc.py` 的 docstring 里：
  1. 盘中开仓的门槛只看前一交易日收盘（笔记是"此刻或前一日任一通过"，框架没有盘中 VIX）；
  2. 尾部预算的 SPY 基准价取最近到期的远期；
  3. 旧档按 L 口径的时点执行（原设计收盘开仓），与 RESULT 旧榜一致。
- **OOS 里 spy_fri2 / spy_fri5 不开仓**：查实是设计本身的结果，不是 bug。
  - spy_fri2：13:30 的 iwm_fri2 先占满周五的尾部预算；
  - spy_fri5：$25k 下每组最大亏损约 $5.2k，整数张不到 1。
  - 与 VS 系笔记"spy_fri2 每年只开 2–5 笔"一致。

## 结果

全段 $25k，2020-12-01 → 2026-09-23。数字由 `python -m scripts evaluate` 产出，全表在 RESULT.md。

| 档 | 新框架 年化 / 回撤（Calmar） | 旧链 slip 0.5 |
|---|---|---|
| VS15（默认） | 44.9% / −13.4%（3.35） | 62.5% / −13.1%（4.76） |
| VS1 | 29.5% / −10.1%（2.93） | 39.7% / −9.1%（4.34） |
| R1 | 16.9% / −19.4%（0.87） | 31.1% / −12.6%（2.47） |
| B4G | 76.4% / −64.8%（1.18） | 103.6% / −61.0%（1.70） |
| SOXLCW1 | 46.2% / −50.4%（0.92） | 57.0% / −43.5%（1.31） |

- **整体**：按对手价成交后，各档年化低 10–25pp，回撤变化不大。VS15 仍是第一，VS / V / L 系的相对顺序基本不变。
- **R / I 系掉得最多**：它们的比例重押在宽价差、薄权利金的流上（spy_thu6_d20_w16、iwm_fri1_d25_w20 的权利金只有最大亏损的 1–2%），两条腿的买卖价差吃掉了大半权利金。
- **判定翻转**：VC2 对 V2 算进步；VSC15 对 VS15、V15 对 L15、V2 对 L2、VS1 对 V1 不算进步。RESULT 的状态列没有改，由用户定。
- **性能**（两轮 pyinstrument 剖析，结果都逐位不变，细节在 PERFORMANCE.md 三）：
  - VS15 run 14.7 s / 2.53 GB → 2.3 s / 1.61 GB；
  - 当时全部 23 档 evaluate 15.5 s / 1.64 GB。

## Alternatives considered

- **用 NautilusTrader 2.0.0rc6 当回测引擎**（记录 8）。
  - 最强的理由：成交规则与本框架一致（市价吃对手价、限价被报价碰到才成交）；Rust 内核；同一份策略代码可以接 IBKR 实盘。
  - 否的原因：
    - 每跑一次都要回放全部报价，单纯回放约 10 分钟、内存装不下，评估要几十个小时；只喂决策时刻的快照能快约 100 倍，但限价单就没法按分钟判断。
    - 多腿价差不能整组成交（#5218），到期只有现金结算标签，还有几个 rc6 的记账问题。
  - 结果：自写 `IB2/scripts` 求速度，订单、合约、持仓的命名向 Nautilus 靠，交叉核对留作后续。
- **保留旧链，只补口径常量与一键准入脚本**。
  - 最强的理由：不用重跑，榜单数字连续，几十个研究脚本不必动。
  - 否的原因：slip 0.5 不是能成交的价格（用户：成交往实盘靠拢、由框架统一、不要自作聪明）；口径散在几十个脚本里，补门禁只能防新增、改不了存量。
  - 旧链保留为只读参考。
- **17 档各写一个独立文件，不抽 `plugin/weekday.py`**。
  - 最强的理由：每个文件自成一体，最贴近"一个策略一个文件"。
  - 否的原因：同一套 400 行机制复制 11 份，以后改一处要同步 11 处。
  - 结果：机制放 plugin，文件只给参数；"一个策略一个文件"指参数与变体在一个文件里。
- **旧档按各自原设计执行**（C80G / B4G / B4XG 是 U 口径收盘开仓，计划 C 是周五 / 周一收盘开、当天收盘 VIX 门槛）。
  - 最强的理由：最忠于当初的想法。
  - 否的原因：RESULT 旧榜里这几行就是在 L 口径（IWM 13:30、SPY 15:50）下跑的，按原设计跑就没有可比的对照。
  - 差别写进了 docstring。
- **SOXL 的日线用 ThetaData 股票 EOD**。
  - 最强的理由：与期权同一数据源。
  - 否的原因：Value 订阅只能取到 2023-06 起，更早的要 STANDARD 订阅（下载被拒）。
  - 结果：改用 yfinance 不复权日线加拆股还原，2023-06 起与 ThetaData 833 天逐日一致。
- **迁完后按新数字重排状态列、或在新框架下重选各档**。
  - 最强的理由：现行各档是在旧成交假设下选的，R / I 系的宽价差流在新框架里几乎不赚。
  - 否的原因：用户定 #62 只复现旧策略的初始想法。
  - 结果：重选、限价挂单等想法记在 #62 记录 14，留给之后的 issue。

## Consequences

- **收益**：
  - 一条命令出准入判定和榜单，口径只有一处定义。
  - 新策略写一个文件（同机制的只写参数）就能 run / evaluate。
  - 回测成交是能在实盘复现的价格；分钟快照可复现。
  - 各档全部在一个引擎里，可以直接互相比。
- **代价**：
  - 榜单数字整体下了一个台阶，与旧链（以及旧笔记里的 L 榜数字）不能直接比。旧链榜保留在 RESULT.md 的"历史对照"。
  - 现行各档的比例是在旧成交假设下选出来的，在新框架里未必最优。
  - 内存峰值比第一轮优化后多约 0.1 GB（为了整列零拷贝而 rechunk）。
- **框架没有模拟的**：
  - 提前行权；
  - 盘后跳空把价外短腿推进价内后的行权；
  - 闲置现金利息；
  - 盘中 VIX。
- **SOXL 的同跌一列会低于 −100%**：在场上限只在开仓时查，权益缩水后在场风险会超过上限。
- **以后改框架或 plugin**：先跑代表档的 bitcheck（挑能覆盖改动所涉插件与数据路径的几档）。有变化就逐条说明原因，写进 PR 与 issue。
- **分支现状**：#62 的工作经 PR #60 squash 进 `dev`；`dev` 上还有 #41 未收尾的轮次，`main` 要等 #41 一起合。

## Related notes

- [评估规范](../process/2026-10-09-evaluation-spec-is-oos-fwd.md)：评估方法与公式，`scripts/evaluate` 是它的实现。
- [探索目标与 Calmar 门槛](../process/2026-10-09-exploration-objective-calmar-gate.md)：硬规矩的来由，对应 `gate.hard_rule`。
- [高负载代码规范](../process/2026-10-09-high-performance-code-rules.md)：旧链的性能规则与实测，现行规则在 `IB2/PERFORMANCE.md`。
- [删除 FWD 段](../process/2026-10-10-drop-fwd-segment.md)：窗口只剩 IS / OOS 的由来（#58，同一 PR）。
- [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)：此后删掉的变体与框架机制（`Tier` 字段、stop 条件单等）。
- 各档的设计：
  - [VS 系](../feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md)、[VSC15 / VC2](../feature/2026-10-09-vsc-vc-tiers-vol-scaled-tail-caps.md)、[V 系](../feature/2026-10-09-v-tiers-inverse-vol-sizing.md)、[L 系与 E1](../feature/2026-10-09-l-tiers-full-l-reselect.md)；
  - [额度顺序](../bug-fix/2026-10-09-l-basis-quota-order-follows-entry-time.md)；
  - [B3](../feature/2026-09-29-b3-book-tail-budget.md)、[B4](../feature/2026-09-29-b4-iwm-fri2-leftover-budget.md)、[B4X](../feature/2026-09-29-b4x-optional-leverage-survival-cap.md)、[B4G / C80G](../feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md)；
  - [计划 C](../feature/2026-09-26-weekend-put-spread-iwm.md)；
  - [SOXL FINAL](../feature/2026-09-26-put-spread-vs-csp-per-round.md)、[SOXL C + W1](../feature/2026-09-27-soxl-spread-entry-exit-friday-round.md)。
