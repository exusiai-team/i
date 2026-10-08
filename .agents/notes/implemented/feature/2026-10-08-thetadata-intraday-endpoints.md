# Agent Note: thetadl 盘中子命令——持仓量、时点报价、分钟报价逐日请求、按月成文件

Status: implemented

## Problem

Value 订阅（issue #6、[IB2/TODO.md](../../../../IB2/TODO.md) 二.2）要下 2020 起的每日持仓量、开仓时点的全链快照和 1 分钟 NBBO，用来验证 15:45–15:55 入场、到期日买回短腿和 SPY 多日流止盈。
`thetadl.py` 只认 EOD：时间列假设是 `created`，一个请求覆盖一整个月，结果整块进内存再写盘。盘中数据有三处不合：

- 时间列叫 `timestamp`（带 America/New_York 时区），没有 `created`；`_is_raw`、`_subset`、`Job.coverage` 都会把它当成残文件。
- `option_history_quote` 和 `option_at_time_quote` 在 `expiration="*"` 时只接受单日：服务端返回 `INVALID_ARGUMENT: If expiration='*', then start and end must be the same`（2026-10-08 实测 at-time；quote 的 SDK 签名本来就是单个 `date`）。
- 量大：SPY 一天、到期 ≤ 10 天、09:30–16:00 的 1 分钟报价是 907,902 行，一个月约 2 千万行，整月装进内存再写不现实。

## Decision

### 子命令与文件名

| 子命令 | SDK 方法 | 请求粒度 | 文件名（`<cache>/<SYM>/`） |
|---|---|---|---|
| `option-oi` | `option_history_open_interest(expiration="*", max_dte)` | 一个月一次 | `<SYM>_oi[_put\|_call]_dte<N>_<YYYYMM>.parquet` |
| `option-at-time` | `option_at_time_quote(expiration="*", time_of_day, max_dte)` | 逐日 | `<SYM>_at<HHMM>[_sr<N>][_put\|_call]_dte<N>_<YYYYMM>.parquet` |
| `option-quote` | `option_history_quote(date, expiration="*", interval, start_time, end_time, max_dte)` | 逐日 | `<SYM>_quote_<interval>_<HHMM>-<HHMM>[_sr<N>][_put\|_call]_dte<N>_<YYYYMM>.parquet` |

- 文件名带齐区分数据的参数（interval、时间窗、时点、行权价段、单边、max_dte），`_parse_name` 能原样读回，`Job.identity()` 也包含这些参数，1 分钟和 5 分钟、全天和尾盘不会混。
- 盘中子命令必须给 max_dte：不限到期日的单日全链过大，没有研究用途。`--times` 给多个时点时每个时点一套文件；`--newest-first` 从近往远排队。
- `option-greeks1` 不做：Value 账户请求 `option_history_greeks_first_order` 返回 `PERMISSION_DENIED: Requesting an option endpoint requiring a standard subscription`（2026-10-08 实测）。同步标的价只能来自 IB 分钟线（issue #8）。

### 逐日分片、按月流式拼接

DAILY 端点（at-time、quote）的月任务在 `Downloader._daily` 里逐日调用 `_call(job, d, d, checkpoint=True)`：每天的原始响应落成 `.parts/<身份哈希>/<YYYYMMDD>_<YYYYMMDD>.parquet`，周末不请求、节假日写 `.nodata` 分片。
整月走完后把分片按日期 `scan_parquet` 再 `concat`，`_atomic_parquet` 用 `sink_parquet(maintain_order=True)` 流式写成月文件，内存里同时只有一天的响应。

- 中途失败时已成功的日分片保留，下次只请求缺的日子；月文件写成后才清理分片。
- 当月未走完的块照旧写 `_partial` 和 `progress.json` 水位，续传时把旧 `_partial` 也作为扫描源拼进去。
- 一个月任务内部的日子串行；N 个请求槽由不同月份并行占满（见[按订阅档决定起点与请求槽数](../process/2026-10-08-thetadata-tier-n-slots.md)）。

### 请求太大时按到期日拆

单日请求不能再二分日期。`_single_day` 包装 at-time / quote：`expiration="*"` 报 `large` 时，用 `option_list_expirations` 取 d..d+max_dte 内的到期日逐个请求，原样串接；单个到期日无数据就跳过。2026-10-08 的 SPY dte10 全天请求没有触发 570，这条路径只有离线测试覆盖。

### 读取视图

- `_is_raw` 认 `created` 或 `timestamp`；`_day(endpoint)` 给出原始响应的交易日（盘中用美东 `timestamp` 的日期）。
- `research_view`：quote / at-time 为 date、minute（美东钟点，`pl.Time`）、expiration、strike、right、bid、ask、bid_size、ask_size；oi 为 date、expiration、strike、right、open_interest。
- 超集复用只在同端点内：interval、时点、strike_range 必须相同；max_dte 大的 ⊇ 小的、call+put ⊇ 单边；quote 的时间窗包含目标时间窗即可（全天文件能读出 15:00–16:00）。`_subset` 改用 `scan_parquet` 加过滤后再收集，读一天不会把整月装进内存。
- 目标在默认 `data/theta/raw` 时，`_sources` 也扫同标的的 `data/extra/theta/raw/<SYM>/`（`paths.THETA_EXTRA`），研究代码不用改路径就能读到订阅期补下的数据。

### 首日实测的数据形态（SPY 2024-03-05，1 分钟，09:30–16:00，dte ≤ 10）

- 13 列：symbol、expiration、strike、right、timestamp、bid_size、bid_exchange、bid、bid_condition、ask_size、ask_exchange、ask、ask_condition；timestamp 为 `Datetime(ms, America/New_York)`。
- 每个合约每天正好 391 行，首行 09:30:00、末行 16:00:00；没有新报价的分钟也给行。09:30:00 那行每个合约的 bid / ask 都是 NaN、size 为 0（开盘前没有可用 NBBO），可用报价从 09:31:00 起。
- Parquet 5.64 B/行（EOD 约 22 B/行），一天 2,322 个合约约 5.1 MB；单请求 27–28 秒，约 3.2 万行/秒。

## Alternatives considered

- **按到期日的多日请求（`expiration=E`、≤ 1 个月区间）**：请求数少，TODO 曾列为备选切法。否掉：要先列出每天在挂的到期日并维护"剩 ≤ N 天"的窗口，文件按到期日分散；单日全链请求在 SPY 上 28 秒、没有触发 570，已经足够快。它保留为 `large` 时的回退。
- **at-time 按月一次请求**：TODO 原计划这样做，请求数少一个数量级。否掉：服务端拒绝 `expiration="*"` 的多日区间。另一个办法是逐个到期日按月请求，但同样要维护到期日窗口；时点快照数据量小，逐日请求可以接受。
- **每天一个文件，不拼成月文件**：不需要流式拼接，续传天然按天。否掉：一个标的五年多就是 1,600 多个文件，`_sources` 每次读取都要列目录、解析文件名；按月和现有 EOD 文件的粒度一致，研究代码的块逻辑不用改。
- **Flat files**：一个文件给全市场一天的分钟报价，请求最少。否掉：只给 Pro，而且只有最近 7 天，拿不到历史。
- **订 Standard 或 Pro 一个月**：Standard 有 2016 起的历史、4 并发、一阶 greeks 和 trade_quote（能判断限价单是否成交），Pro 再到 2012、8 并发。否掉：用户已经订了 Value；按实测速度 Value 2 并发就能在订阅期内下完 P0–P1，2018 年的两次崩盘要的话以后另订一个月 Standard 补。
- **整月 `pl.concat` 后 `write_parquet`**：与 EOD 路径完全一致。否掉：SPY 一个月约 2 千万行，峰值内存数 GB，两个槽同时拼接时更高。

## Consequences

- **收益**：Value 的三类盘中数据都能原样下载、断点续传，研究代码按需读出任意时间窗和 DTE，不往 data/ 写子集。磁盘按 5.64 B/行计，SPY 全天 1 分钟一年约 1.3 GB，比 TODO 按 22 B/行的估算小约 4 倍。
- **代价**：逐日请求使 at-time 的请求数是按月方案的 20 多倍；`.parts` 在月文件写成前要多占一份磁盘。按到期日拆分的回退没有真实触发过。
- **测试**：[test_thetadl_intraday.py](../../../../IB2/test/test_thetadl_intraday.py) 覆盖文件名往返、月文件等于逐日响应原样串接、周末不请求与节假日 `.nodata`、失败后只补缺的日子、`large` 按到期日拆、at-time 与 oi 原样落盘、读取视图与时间窗 / DTE / 单边超集、`--plan` 估算与参数校验、`data/extra` 只在默认缓存下作为来源。
