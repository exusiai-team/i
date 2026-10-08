# TODO：订阅一个月 ThetaData Options Value，一次拿全数据

目标：只付一个月 Options Value（$40），把 IWM/SPY 按星期几价差组合（C80G / B4G / B4XG）上模拟盘前缺的数据一次下完：
盘中 1 分钟期权报价（验证 15:45–15:55 入场、到期日买回短腿、SPY 多日流止盈）和 2020 起的真实 EOD（把唯一口径 U 的样本往前延到 2022 熊市、2020 疫情）。
只下真实报价，不合成。已有的执行核验提案：[盘中报价核验](../.agents/notes/proposed/testing/2026-09-26-sell-put-intraday-quote-backtest.md)。

付费前把代码、清单、估算全部做完，订阅当天就开跑；订阅期的 30 天只用来下载和核对。

---

## 一、调研结论（2026-10-08 核实）

### 1. Options Value 能拿什么

来源：[Subscriptions](https://thetadata.net/docs/Articles/Getting-Started/Subscriptions.html)、[Pricing](https://www.thetadata.net/pricing)、各接口文档页（页首标注可用档位）、本地 SDK `thetadata` 1.0.12 源码。

| 项 | Value | 备注 |
|---|---|---|
| 价格 | $40/月，月付，随时取消 | 不按比例退款；取消后用到当期结束（ToS 14.1–14.3）。续费前必须手动取消 |
| 历史起点 | 2020-01-01 | Free 2023-06、Standard 2016-01、Pro 2012-06 |
| 并发 | 2 个请求，全账户共享 | Standard 4、Pro 8；付费档不限每分钟次数；超出的请求排队（默认 16），队列满返回 429 |
| 可用接口 | EOD、quote（最细 1 分钟）、at_time quote、OHLC、open_interest、list 系列，以及 quote / OI / OHLC 快照 | 接口文档页标 "Value Standard Pro" |
| **不可用** | 1 分钟以下（tick 级）、trade、trade_quote、greeks EOD、二三阶 greeks、flat files、股票盘中、指数价格 | trade / trade_quote / greeks EOD 的文档页只标 Standard、Pro；flat files 只给 Pro，且只有最近 7 天；股票和指数要另买订阅，Options 订阅不含标的数据 |
| **待确认** | 一阶 greeks、implied_volatility | Subscriptions 页写 Value 含 "Implied Volatility, Greeks 1st Order"，两个接口的文档页却只标 Standard、Pro。付费前问客服（二.1），首日实测 |
| 指数期权 | 定价页写 "100% market coverage"，按字面应覆盖 SPXW / RUTW | 文档没有明确写，付费前问客服（二.1） |

### 2. 各接口的限制（决定请求怎么切）

| 接口 | `expiration=*` | 多日区间 | `max_dte` | 用途 |
|---|---|---|---|---|
| `option_history_eod` | ✔ | 无上限说明（现在按月切） | ✔ | 历史 EOD |
| `option_history_open_interest` | ✔ | 无上限说明（文档样例 4 天） | ✔ | 每日持仓量，每天 06:30 ET 发布，反映前一交易日 |
| `option_at_time_quote` | ✔ | ✔，无上限说明 | ✔ | 某一时刻（美东时间）的最后 NBBO，**按日期段一次请求**；必须用整分钟，秒级会极慢甚至卡住 |
| `option_history_quote` | **只限单日** | ≤ 1 个月，且必须指定 expiration | ✔ | 盘中 NBBO；Value 最细 1 分钟（1 分钟以下要 Standard，且只能单日请求） |
| `option_history_trade_quote` | 只限单日 | ≤ 1 个月，必须指定 expiration | ✔ | 每笔成交加当时的 NBBO。**Value 不可用** |
| `option_history_greeks_first_order` / `implied_volatility` | ✘（SDK 要求 `date` 类型，传 `"*"` 抛异常） | ≤ 1 个月 | ✘ | 返回 bid/ask、delta、IV，**另带 `underlying_price`、`underlying_timestamp`**。**Value 是否可用待确认** |
| `option_history_greeks_eod` | ✔，但必须逐日请求 | — | ✔ | 17:15 ET 的 EOD 加全部 greeks 加标的收盘价。**Value 不可用** |

- interval quote 每行 = 该时间戳时刻的最后一笔 NBBO。首行是 09:30:00 还是 09:31:00，文档没写，订阅首日实测。
- 时间戳：SDK 把标记为纽约时区的时间戳转成带时区的 `America/New_York`。盘中接口的时间列叫 `timestamp`，**不是 EOD 的 `created`**，`thetadl.py` 的 `_is_raw` / `_subset` / `coverage` 都假设有 `created`。
- greeks 按欧式 Black-Scholes 计算，默认用 SOFR、忽略分红（可以用 `annual_dividend`、`rate_type`、`rate_value` 覆盖）；另有二叉树的美式版本。研究里的 Δ 仍用 `chain.py` 的平价远期 + Black-76 自己算，与 EOD 回测口径一致；greeks 接口主要用它带的同步标的价。Value 没有 greeks 时，同步标的价全靠 IB 分钟线（二.4）。
- SPY、IWM 在 CTA 磁带上，标的数据和 greeks 都从 2020-01-01 起，与 Value 的历史起点相同。
- SDK 坑：`max_dte=0`、`strike_range=0`、`rate_value=0.0` 这类值为假的参数会被静默丢弃；没有分页、重试、超时，大响应整个放进内存。
- SDK 走 gRPC（`mdds-01.thetadata.us:443`），不需要本地 Java Theta Terminal。
- 每天 00:00–01:45 ET 拿不到前一天的数据，排队时避开这个时段。

### 3. 各标的的到期日（免费档 `option_list_expirations` 实测）

| 标的 | 周一 | 周二 | 周三 | 周四 | 能做的流从哪年起 |
|---|---|---|---|---|---|
| IWM | 2021 年 11 个，2022 起每周都有 | 2024-04 | 2021 年 14 个，2022 起每周都有 | 2024 | 周五→周一、周一→周三：**2021 下半年起**；周五→周二、周一→周二：2024-04 起（此前用 RUTW 补） |
| RUTW | 2021 起 | 2024 | 2021 起 | 2024 | 2021 起，可给 IWM 补缺 |
| SPY | 2018-02 起 | 2023 | 2016-09 起 | 2023 | spy_fri1_w：2018-02 起；spy_fri5 / spy_thu6：2016 起 |
| SPXW | 2016–2017 起 | 2022 | 2016 起 | 2022 | 2016 起；2022-05-16 以前只在周一、三、五报价 |
| QQQ | 2021 起 | 2023 | 2021 起 | 2023 | 2021 起 |

Value 只到 2020-01，所以 IWM 系往前延只有 2021-06 → 2023-05 有用（含 2022 熊市），SPY / SPXW 能回到 2020-01（含 2020-03 疫情、2022 熊市）。
2018-02 Volmageddon、2018 Q4 拿不到，要的话另订一个月 Standard。

### 4. 数据量估算

来源：本地 EOD 每天的合约数，到期 ≤ 10 个自然日，put + call。

| 标的 | 2023-07 | 2025-01 | 2026-08 | 其中行权价在 0.80–1.05 × 现价之间的 |
|---|---|---|---|---|
| IWM | 700 | 1,245 | 1,461 | 约 2/3 |
| SPY | 2,094 | 1,917 | 2,986 | 约 70% |
| QQQ | 1,970 | 2,140 | 3,132 | 约 65% |
| RUTW | ≥ 1,556 | ≥ 1,792 | ≥ 2,434 | 本地只存了 dte7 / sr60，偏少 |
| SPXW | 2,810 | 3,415 | 4,548 | 约 70% |

全天 1 分钟报价每个合约约 391 行（09:30–16:00），由此估算：

| 下载块 | 天数 | 行数 | 按 22 B/行（EOD 实测）估磁盘 | 单流 2k–8k 行/秒（免费档实测）时，2 并发耗时 |
|---|---|---|---|---|
| IWM 全天 1 分钟，2021-06 → 2026-09，到期 ≤ 10 天 | ~1,330 | ~0.6 B | ~13 GB | 10–42 h |
| SPY 全天 1 分钟，2020-01 → 2026-09，到期 ≤ 10 天 | ~1,690 | ~1.7 B | ~37 GB | 30–118 h |
| SPXW 全天 1 分钟，2020 起 | ~1,690 | ~2.5 B 以上 | ~55 GB | 43–170 h，**不做全天** |
| at_time quote：5 个时点 × 5 个标的 × 每月一个请求，2020 起 | — | ~0.07 B | ~1.5 GB | 3–6 h |
| EOD 补 2020-01 → 2023-05：IWM、SPY、QQQ、SPXW、RUTW、SOXL | 41 个月 × 6 | — | ~0.5 GB | 约 1–2.5 h（每月 30–70 秒） |

- 磁盘：E: 剩 241 GB。全做（不含 SPXW 全天）约 55 GB，可以接受；SPXW、RUTW、QQQ 只取开仓时段。
- 吞吐是最大的不确定：免费档每秒 2k–8k 行，付费档、盘中接口都没测过，2 并发能否线性放大也没测过。P1 最坏约 160 h，占订阅期四分之一。**首日实测后按（三）的降级顺序收缩。**

### 5. 现有代码要改的地方

来源：`download/thetadl.py`。

- `FIRST = date(2023, 6, 1)`（:51）在 `plan_series`（:394）、`load_range`（:803）里写死，要改成按订阅档决定。SDK 认证后会记下 `options_subscription`，可以直接读。
- 并发写死成单线程：`ThreadPoolExecutor(max_workers=1)`（:760），请求槽 `request_slot` 是单个文件锁（:124）。`Downloader` 的 `requests`、`limits`、`timings` 没加锁就在改。要做成 N 槽（Value 是 2）、线程安全。
- 每加一个接口要同时改：`ENDPOINTS`（:233）、`TRANSFORMS` / `SCHEMAS`（:243–247）、`_SORT`（:441）、`_parse_name` 的正则（:452）、`_superset`（:477）、`plan_series` 的命名（:398–406）、`main` 的 argparse 和参数校验。
- 文件名和 `identity()` 必须包含 interval 和时间窗，否则 1 分钟与 5 分钟的数据分不开。
- `_is_raw`、`_subset`、`_slim_option`、`Job.coverage` 都假设有 `created` 列，盘中数据要分开处理。
- `_kind` 按异常文本分类：`denied` 停整个队列，`large` 对半拆日期区间。盘中单日请求拆不了日期，只能拆 expiration 或行权价段。
- 锁文件名 `thetadata-free-request.lock`，以及 `AGENTS.md` 规则 5 的"免费档单会话"都要更新。
- 回测侧：`opt/data.py` 只读 10 列研究视图（date、expiration、strike、right、bid、ask、close、volume、bid_size、ask_size）。`chain.py` 的平价远期只要每个到期日平值附近 5 档的 call 和 put，所以盘中数据要 put + 平值附近的 call。

### 6. 服务条款风险（付费前必须先解决）

- ToS 1.1：只许个人、非商业使用。
- ToS 2.1(i)：不得"archive, download, reproduce…"任何内容。
- ToS 12.2：终止后要删除"Services"，并在 30 天内书面证明。
- 下载的数据算不算"Services"，条款没写清楚，**一个月下载、长期保留属于灰色地带**。

---

## 二、付费前（免费档阶段）

### 1. 问客服（support@thetadata.net），拿到书面答复再付费

- [ ] 个人研究在本地存档下载的历史数据、退订后继续使用，是否允许（引 ToS 2.1(i)、12.2）。**答复不允许就不订。**
- [ ] Options Value 是否包含 SPXW、RUTW 等指数期权的 2020 起盘中 quote。
- [ ] Options Value 是否包含一阶 greeks 和 implied_volatility（Subscriptions 页说有，接口文档页只标 Standard、Pro）；有的话，指数期权返回的 `underlying_price` 在没有指数订阅时是否可用。
- [ ] 错误码 570 LARGE_REQUEST 的指引：单个请求建议最多多少行或天数。`history/quote` 用 `expiration=*` 加 `max_dte` 取单日全链，有没有上限。
- [ ] 订阅从付款当天起算还是按自然月，取消后能否用到当期结束。

### 2. 下载器改造（`download/thetadl.py`，全部有离线单测）

- [ ] `FIRST` 改成按档位：从 client 的订阅信息读，免费档仍是 2023-06-01，Value 是 2020-01-01；`--plan` 输出里要显示当前档位。
- [ ] N 槽并发：
  - 请求槽从单个文件锁改成 N 个槽（Value 是 2），跨进程仍互斥；
  - `Downloader` 的计数和 limits 改成线程安全；
  - 每个工作线程一个 client，或者确认共享 client 线程安全；
  - 新增并发单测（2 槽同时在用、第 3 个请求等待、出错后释放槽）。
- [ ] 新增子命令。每个子命令都原样保存 SDK 返回的全部列（遵守 `AGENTS.md`），文件名带 interval、时间窗、max_dte：

  | 子命令 | SDK 方法 | 切法 | 文件名（`data/theta/raw/<SYM>/`） |
  |---|---|---|---|
  | `option-oi` | `option_history_open_interest(expiration="*", max_dte)` | 按月 | `<SYM>_oi_dte<N>_<YYYYMM>.parquet` |
  | `option-at-time` | `option_at_time_quote(expiration="*", time_of_day, max_dte)` | 按月，每个时点单独一个文件 | `<SYM>_at<HHMM>_dte<N>_<YYYYMM>.parquet` |
  | `option-quote` | `option_history_quote(date=d, expiration="*", interval, start_time, end_time, max_dte)` | 按天请求，用现有的 `.parts` 断点机制拼成月文件 | `<SYM>_quote_<interval>_<HHMM>-<HHMM>_dte<N>_<YYYYMM>.parquet` |
  | `option-greeks1`（Value 有权限才做，见二.1） | `option_history_greeks_first_order(expiration=E, start_date, end_date, interval)` | 按到期日；每个到期日只取它剩 ≤ N 天的那段，≤ 1 个月 | `<SYM>_greeks1_<interval>_<HHMM>-<HHMM>_exp<YYYYMMDD>.parquet` |

  - [ ] 盘中文件用 `timestamp` 列判断覆盖范围和是否原样，不再假设有 `created`。
  - [ ] `large` 错误：单日请求不能再拆日期，改为按 expiration 拆（先用 `option_list_expirations` 列出当天在挂的到期日），再不行按行权价段拆。
  - [ ] `--plan` 给出请求数、预计行数（按（一.4）的每天合约数 × 每天分钟数）、预计磁盘占用。
  - [ ] 原样保存的测试：在 `test_thetadl_raw.py` 的假 client 里加上述方法；补文件名往返解析、续传、`.nodata` 的测试。
- [ ] `load_range` / `load_cached` 加盘中视图（在内存里转成 date、minute、expiration、strike、right、bid、ask、bid_size、ask_size），不往 `data/` 写任何子集。
- [ ] `AGENTS.md` 的 `data/` 表加新文件名；改动用 write-notes-like-deepseek 写进 `.agents/notes/`（含否掉的方案：flat files、Standard 档、Pro 档）。

### 3. 清单和排期

- [ ] 生成订阅期的任务清单 `sellput/explore/theta_value/manifest.parquet`，每行是标的 × 子命令 × 时间块 × 参数，带优先级和预计行数；下载器按这张表跑，可续传。
- [ ] 用免费档 EOD 补齐 2023 年以前各标的每天的合约数估计，用来细化（一.4）；2020–2022 年按 2023 年的比例外推。
- [ ] 确认 E: 留出 ≥ 80 GB；必要时先清掉 `data/theta/<SYM>/` 的旧快照（**先问用户**）。

### 4. 不依赖订阅、先做的（IB）

- [ ] IB 下载 1 分钟线，含盘后（`useRTH=False`）：
  - IWM、SPY 从 2020 起，`TRADES` 和 `MIDPOINT` 都下；
  - VIX、VIX3M、RUT 指数从 2020 起，`TRADES`。
  - 这些给盘中回测做开仓门（VIX ≤ 30、VIX/VIX3M < 1）、同步标的价，以及盘后行权风险。Value 没有 greeks 时，这是唯一的同步标的价来源。
  - 先确认 `ibdata.py` 对 `Index("VIX","CBOE")`、`Index("VIX3M","CBOE")`、`Index("RUT","RUSSELL")` 的拉取和翻页正常。
- [ ] IB 的分钟线和免费档 EOD 收盘价逐日对一遍，确认时区和是否复权。

### 5. 付费前的最后检查

- [ ] 全部单测通过：`python -B -m unittest discover -s IB2/test -p 'test_*.py'`。
- [ ] 确认没有免费档下载进程在跑（订阅后账户相同，不要两个会话抢）。
- [ ] 日历上记下续费日的前一天：**取消续费**。

---

## 三、订阅当月

### 第 1 天：冒烟测试与测速（结果写进笔记再开大批量）

- [ ] 拿 `sellput/explore/multi_engine_research/out/n5_execution_pilot/contract_days.csv` 里的 28 个合约、80 个合约日试 `option-quote`（1 分钟，09:30–16:00）。核对：
  - 返回的列名和类型；
  - 时间戳的时区；
  - 首行是 09:30:00 还是 09:31:00；
  - 没有新报价的分钟是否也给一行；
  - 16:00 那行和 17:15 EOD 盘口差多少。
- [ ] 同一天的 SPY 分别用 `expiration="*"` + `max_dte=10` 单日一个请求、和按到期日的多日请求，比较耗时、行数和是否触发 570。定下 `option-quote` 的切法。
- [ ] `max_dte=10` 和 `strike_range` 各测一次速度（免费档 EOD 上 strike_range 反而更慢）。
- [ ] 测 1、2 并发的总吞吐（行/秒），按实测重算（一.4）的耗时，并定降级档。
- [ ] `option_history_greeks_first_order` 试 IWM 一个到期日：先确认 Value 有没有权限；有的话确认 `underlying_price` 有值，看它比 quote 慢多少。
- [ ] SPXW、RUTW 各试一天 quote：确认指数期权有权限。
- [ ] `option_at_time_quote` 试一个月 × 一个时点：确认多日加 `expiration="*"` 可用。

### 优先级队列（从高到低，前一档跑完再跑下一档；2 个槽一直排满）

**P0：核心，第 1–3 天完成**

- [ ] EOD 2020-01 → 2023-05：
  - IWM dte50、SPY dte50、QQQ dte50、SPXW dte60、RUTW dte50；
  - SOXL 下 put_eod dte45 和 option-eod dte45 两份（call+put，给平价远期用）。
  - 和现有文件同名同参数，把 U 口径直接往前延。
- [ ] 持仓量 2020-01 → 2026-09：IWM、SPY、RUTW、SPXW、QQQ，dte50。
- [ ] at_time quote，dte10，put + call：
  - 时点：15:30、15:45、15:50、15:55、16:00；
  - IWM、RUTW、QQQ 从 2021-01 起，SPY、SPXW 从 2020-01 起。
  - 这是逐日开仓决策用的全链快照，数据量小。

**P1：IWM / SPY 全天 1 分钟报价，第 3–15 天**

- [ ] IWM `option-quote` 1 分钟，09:30–16:00，dte10，put + call，2021-06 → 2026-09。
- [ ] SPY 同上，2020-01 → 2026-09，**从近往远下**，时间不够时保住最近几年。

**P2：补位和对照，第 15–25 天**

- [ ] RUTW `option-quote` 1 分钟，15:00–16:00，dte10，2021-01 → 2024-06（IWM 周二到期挂牌前的补位），到期日当天取全天。
- [ ] IWM、SPY 的 `option-greeks1` 1 分钟，15:30–16:00，2021 起（Value 有权限才做）：同步标的价与服务器端 Δ，用来对照自己算的 Δ。
- [ ] SOXL `option-quote` 1 分钟，全天，dte30，2020 起（给二.2、二.4 的 SOXL 策略）。

**P3：有余量再做**

- [ ] SPXW、QQQ `option-quote` 1 分钟，15:00–16:00，dte10。
- [ ] VIX 期权 EOD 2020-01 → 2023-05（dte120，旧研究用过）。

### 吞吐不够时的降级顺序

1. P1 的时间窗从全天缩到 09:30–09:35 加 14:30–16:00：开仓用 15:45–15:55，止盈要看盘中，先保留尾盘。
2. 只取在场合约的全天数据：清单来自 `opt/b7_research/out/intraday_contracts.csv`（3,888 笔），换成按到期日的多日请求。
3. 行权价段收窄到 0.80–1.05 × 现价（`strike_range`，先确认速度）。
4. SPY 只保 2022 起（含 2022 熊市）。

### 每天要做的

- [ ] 早上看前一天日志：失败块、`.nodata` 数、累计行数、磁盘余量；落后计划就按降级顺序收缩。
- [ ] 每完成一个标的 × 子命令，抽 3 天和本地 EOD 交叉核对（16:00 报价对 17:15 EOD 的 bid/ask、合约集合）。

### 退订前（续费日前 ≥ 2 天）

- [ ] 所有块都没有 `_partial`，`--plan` 显示没有缺的块（或者缺的块已列成清单，确认放弃）。
- [ ] 抽样逐值校验：每个子命令随机 20 个块重新下载，和存档逐值比对。
- [ ] **在 ThetaData 后台取消续费**，截图留证。
- [ ] 按客服答复处理保留问题（二.1）。

---

## 四、数据到手后的研究（不占订阅期）

- [ ] 执行核验，即提案第一步：80 个合约日在 15:50 的盘口和 EOD 盘口差多少，16 笔基准交易能不能按限价成交（Value 没有成交数据，只能看 NBBO 是否触到限价）。
- [ ] 盘中版 U 口径：
  - 15:50 按当时可见的链选行权价，不能用 EOD 倒填；
  - 到期日 15:50–15:55 的买回带按真实盘口；
  - SPY 多日流的止盈 GTC 按分钟触发，加"报价 N 分钟内更新过才算"的防误触发规则；
  - 和 EOD 版逐单并排对比。
- [ ] EOD 延长样本：
  - U 口径从 2021-06（IWM 系）、2020-01（SPY 系）起重跑 C80G、B4G、B4XG；
  - 尤其看 2022 年。2022 年 VIX > 30 的日子多，开仓门会挡掉不少，要单独列出来；
  - 样本延长以后的结论只能作样本外检验，**不能拿来重新选参**，除非另定冻结规则。
- [ ] 结果写进 `sellput/README.md` 和 `.agents/notes/`；在 IBKR 模拟盘冻结规则，开始积累前向样本。

---

## 五、风险与未决问题

- **服务条款**：长期保留下载数据可能违反 ToS 2.1(i) 和 12.2，要以客服的书面答复为准。
- **吞吐**：盘中接口在付费档的速度没测过，P1 全做需要约 40–160 小时的 2 并发时间，靠首日测速决定。
- **greeks / IV 权限**：Value 有没有一阶 greeks 和 IV，文档前后矛盾。没有的话，同步标的价只能用 IB 分钟线，服务器端 Δ 对照取消。
- **没有成交数据**：Value 不含 trade / trade_quote，限价单能否成交只能按 NBBO 推断，会偏乐观或偏保守，核验时要写明。
- **样本起点 2020-01**：拿不到 2018-02 Volmageddon、2018 Q4；要的话以后另订一个月 Standard 补 2016–2019。
- **指数期权**：SPXW、RUTW 的覆盖只是推断。
- **口径不一致**：盘中报价是 16:00 及以前的 NBBO，EOD 是 17:15 的 NBBO，两者本来就不同。核验时要分清"时点差"和"数据源差"。
- **文档自相矛盾**：免费档限制（20/分、30/分、1 并发）、ETH 覆盖年份、FAQ 说没有 flat files、Value 的 greeks 权限。都以实测为准。
