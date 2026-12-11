# Agent Note: thetadl 盘中子命令——持仓量、时点报价、分钟报价逐日请求、按月成文件

Status: implemented

## Problem

Value 订阅（issue #6、[IB2/TODO.md](https://github.com/silverwolfxai/i/blob/d2c6e57/IB2/TODO.md) 二.2）要下 2020 起的每日持仓量、开仓时点的全链快照和 1 分钟 NBBO，用来验证 15:45–15:55 入场、到期日买回短腿和 SPY 多日流止盈。
`thetadl.py` 只认 EOD：时间列假设是 `created`，一个请求覆盖一整个月，结果整块进内存再写盘。盘中数据有三处不合：

- 时间列叫 `timestamp`（带 America/New_York 时区），没有 `created`；`_is_raw`、`_subset` 都会把它当成残文件。
- `option_history_quote` 和 `option_at_time_quote` 在 `expiration="*"` 时只接受单日：服务端返回 `INVALID_ARGUMENT: If expiration='*', then start and end must be the same`（2026-10-08 实测 at-time；quote 的 SDK 签名本来就是单个 `date`）。
- 量大：SPY 一天、到期 ≤ 10 天、09:30–16:00 的 1 分钟报价是 907,902 行，一个月约 2 千万行，整月装进内存再写不现实。

## Decision

### 子命令与文件名

| 子命令 | SDK 方法 | 请求粒度 | 数据集与文件名（hive 月分区 `<数据集>/underlying=<SYM>/year=/month=/`） |
|---|---|---|---|
| `option-oi` | `option_history_open_interest(expiration="*", max_dte)` | 一个月一次 | `option_oi`：`<SYM>_oi[_put\|_call]_dte<N>_<YYYYMM>.parquet` |
| `option-at-time` | `option_at_time_quote(expiration="*", time_of_day, max_dte)` | 逐日 | `option_at`：`<SYM>_at<HHMM>[_sr<N>][_put\|_call]_dte<N>_<YYYYMM>.parquet` |
| `option-quote` | `option_history_quote(date, expiration="*", interval, start_time, end_time, max_dte)` | 逐日 | `option_quote_<interval>`：`<SYM>_quote_<interval>_<HHMM>-<HHMM>[_sr<N>][_put\|_call]_dte<N>_<YYYYMM>.parquet` |

布局与读写入口见 [IB2 全部数据一个 hive 布局](../architecture/2026-10-20-ib2-data-hive-single-entry.md)。

- 文件名带齐区分数据的参数（interval、时间窗、时点、行权价段、单边、max_dte），`_parse_name` 能原样读回，`Job.identity()` 也包含这些参数，1 分钟和 5 分钟、全天和尾盘不会混。
- 盘中子命令必须给 max_dte：不限到期日的单日全链过大，没有研究用途。`--times` 给多个时点时每个时点一套文件；`--newest-first` 从近往远排队。
- `option-greeks1` 不做：Value 账户请求 `option_history_greeks_first_order` 返回 `PERMISSION_DENIED: Requesting an option endpoint requiring a standard subscription`（2026-10-08 实测）。同步标的价只能来自 IB 分钟线（issue #8）。

### 逐日分片、按月流式拼接

DAILY 端点（at-time、quote）的月任务在 `Downloader._daily` 里逐日调用 `_call(job, d, d, checkpoint=True)`：每天的原始响应落成 `.parts/<身份哈希>/<YYYYMMDD>_<YYYYMMDD>.parquet`，周末不请求、节假日写 `.nodata` 分片。
整月走完后把分片按日期 `scan_parquet` 再 `concat`，`_atomic_parquet` 用 `sink_parquet(maintain_order=True)` 流式写成月文件，内存里同时只有一天的响应。

- 中途失败时已成功的日分片保留，下次只请求缺的日子；月文件写成后才清理分片。
- 只下整月：未走完的当月、被 `--end` 截断的月不下，没有 `_partial` 和 `progress.json` 水位；`.parts` 只是下载中的检查点，月文件写成即删。
- 单进程下载时一个月任务内部的日子串行，N 个请求槽由不同月份并行占满（见[按订阅档决定起点与请求槽数](../process/2026-10-08-thetadata-tier-n-slots.md)）；多进程时按天分配，见下一节。

### 两个槽用两个子进程，共用一个登录会话

SDK 在 Python 里逐行解码，分钟报价的瓶颈是客户端 CPU（单请求时进程占用约 80%）。同一进程两个线程受 GIL 限制：实测 SPY + QQQ 各 5 天，2 线程 3.5 万行/秒，1 线程 3.9 万行/秒，线程反而更慢。
2026-10-11 起解码已换成 numba（约 80 万行/秒），瓶颈回到网络，见[换掉官方 SDK 的逐值解码](../process/2026-10-11-thetadata-fast-decode-network-first.md)。2026-10-31 起子进程与 `SharedSession` 已删除，逐日下载改由单进程线程池做，见[单进程线程池](../architecture/2026-10-31-thetadl-single-process-thread-pool.md)；下面三条保留当时的做法与理由。

- 给了 `client_factory` 且槽数 > 1 时，`Downloader` 把盘中月块的逐日下载交给 slots 个 spawn 子进程（`_fetch_days_in_child`），子进程只把计数传回来，分片已在磁盘上；父进程负责拼月文件和写盘。EOD 端点仍用线程（瓶颈在服务端，2 线程实测快 1.5 倍）。
- 子进程按父进程的槽数抢跨进程请求槽；只给 1 个槽时所有子进程会挤在 0 号槽上串行（实测等待 27.9 秒，已修正）。
- **同一账户新登录会让旧会话失效**：第二个 `ThetaClient` 登录后，第一个的请求返回 `UNAUTHENTICATED: Invalid session ID. This can occur if more than one terminal is running`（2026-10-08 实测）。子进程因此不能各自登录，而是用 `SharedSession`（会话 uuid 与订阅字段，可 pickle）经 `ThetaClient(existing_authorized_client=...)` 沿用父进程的会话。
- 同一原因，下载期间不能在别的机器或 Theta Terminal 用同一账户登录。`_kind` 把 "Invalid session ID" 归为 `session`：先按瞬时错误重试（刚登录时偶尔出现一次），重试用完后与 `denied` 一样停止整个队列，不会两边互相踢。
- 实测 2 子进程：SPY + QQQ 各 5 天共 747.5 万行用 131.4 秒，约 5.7 万行/秒，是单进程的 1.46 倍。
- 子进程任务的粒度是一天，不是一个月块：按月块分时，SDK 请求时间只有墙钟 × 槽数的 92–93%（2026-10-09 SPY、RUTW 批次实测），空的是批尾只剩一个月块、另一个槽闲着的时候。按天提交后进程池按顺序领取，最后一个月块的日子也分到两个进程；每个子进程复用一个沿用父进程会话的 client。某天出错时取消还没开始的日子，避免会话失效后每天各重试一轮。

### 请求太大或服务端数据损坏时逐级缩小

单日请求不能再二分日期。`_single_day` 包装 at-time / quote：`expiration="*"` 报 `large`，或报服务端数据损坏（`_kind` 的 `corrupt`），就交给 `_isolate` 逐级缩小：

1. `option_list_expirations` 取 d..d+max_dte 内的到期日，逐个请求；
2. 某个到期日仍失败，拆成 put、call 两边；
3. 某一边仍失败，用 `option_list_strikes` 逐个行权价请求；
4. 单个行权价仍损坏就跳过，记进线程局部的 gaps；`Downloader._call` 把它写成日分片旁的 `.gaps.json`，月文件写成时 `_store_gaps` 汇总成 `<块>.gaps.json`。

`corrupt` 不当瞬时错误重试：同一请求必然再错。实测 RUTW 2021-03-04（15:00–16:00，dte10）的全链请求返回 `INTERNAL: Corrupt FIT data: record has more fields than the established tick width (1)`，
缩小后只有 2021-03-12 到期、行权价 2110 的 call 一个合约取不到，当天其余 75 万行照常落盘。
同类的另一种报法是 `INVALID_ARGUMENT: Wrong number of data fields, expecting 11, got 6`（RUTW 2022-08-01，同样 15:00–16:00、dte10，次日正常），`_kind` 也归为 `corrupt`。`.gaps.json` 和 `.nodata` 一样是覆盖说明，研究代码用到这些合约时要先查它。
SPY dte10 全天请求没有触发 570，按"太大"拆分只有离线测试覆盖。

### 读取视图

- `_is_raw` 认 `created` 或 `timestamp`；`_day(endpoint)` 给出原始响应的交易日（盘中用美东 `timestamp` 的日期）。
- `research_view`：quote / at-time 为 date、minute（美东钟点，`pl.Time`）、expiration、strike、right、bid、ask、bid_size、ask_size；oi 为 date、expiration、strike、right、open_interest。
- 超集复用只在同端点内：interval、时点、strike_range 必须相同；max_dte 大的 ⊇ 小的、call+put ⊇ 单边；quote 的时间窗包含目标时间窗即可（全天文件能读出 15:00–16:00）。`_subset` 改用 `scan_parquet` 加过滤后再收集，读一天不会把整月装进内存。
- `_sources` 只读该标的与目标区间相交的 hive 分区（`hive.dirs`），默认数据根是 `data/extra`（`paths.EXTRA`）。

### 首日实测的数据形态（SPY 2024-03-05，1 分钟，09:30–16:00，dte ≤ 10）

- 13 列：symbol、expiration、strike、right、timestamp、bid_size、bid_exchange、bid、bid_condition、ask_size、ask_exchange、ask、ask_condition；timestamp 为 `Datetime(ms, America/New_York)`。
- 每个合约每天正好 391 行，首行 09:30:00、末行 16:00:00；没有新报价的分钟也给行。09:30:00 那行每个合约的 bid / ask 都没有价格、size 为 0（开盘前没有可用 NBBO；原生格式里是 0，旧官方格式是 NaN，见[视图只认原生格式](../architecture/2026-12-01-thetadata-native-only-views.md)），可用报价从 09:31:00 起。
- Parquet 按 zstd level 19 是 4.94 B/行（polars 默认压缩 5.68 B/行；EOD 约 17 B/行），一天 2,322 个合约约 4.5 MB；单请求 27–28 秒，约 3.2 万行/秒。

## Alternatives considered

- **按到期日的多日请求（`expiration=E`、≤ 1 个月区间）**：请求数少，TODO 曾列为备选切法。否掉：要先列出每天在挂的到期日并维护"剩 ≤ N 天"的窗口，文件按到期日分散；单日全链请求在 SPY 上 28 秒、没有触发 570，已经足够快。它保留为 `large` 时的回退。
- **at-time 按月一次请求**：TODO 原计划这样做，请求数少一个数量级。否掉：服务端拒绝 `expiration="*"` 的多日区间。另一个办法是逐个到期日按月请求，但同样要维护到期日窗口；时点快照数据量小，逐日请求可以接受。
- **每天一个文件，不拼成月文件**：不需要流式拼接，续传天然按天。否掉：一个标的五年多就是 1,600 多个文件，`_sources` 每次读取都要列目录、解析文件名；按月和现有 EOD 文件的粒度一致，研究代码的块逻辑不用改。
- **Flat files**：一个文件给全市场一天的分钟报价，请求最少。否掉：只给 Pro，而且只有最近 7 天，拿不到历史。
- **订 Standard 或 Pro 一个月**：Standard 有 2016 起的历史、4 并发、一阶 greeks 和 trade_quote（能判断限价单是否成交），Pro 再到 2012、8 并发。否掉：用户已经订了 Value；按实测速度 Value 2 并发就能在订阅期内下完 P0–P1，2018 年的两次崩盘要的话以后另订一个月 Standard 补。
- **每个子进程各自登录**：最简单，不碰 SDK 的会话字段。否掉：新登录会让上一个会话失效，两个子进程会互相踢下线。
- **继续用线程，靠 GIL 释放重叠网络等待**：不用多进程。否掉：实测 2 线程比 1 线程还慢，解码是纯 Python。
- **整月 `pl.concat` 后 `write_parquet`**：与 EOD 路径完全一致。否掉：SPY 一个月约 2 千万行，峰值内存数 GB，两个槽同时拼接时更高。

## Consequences

- **收益**：Value 的三类盘中数据都能原样下载、断点续传，研究代码按需读出任意时间窗和 DTE，不往 data/ 写子集。磁盘按 4.94 B/行计，SPY 全天 1 分钟一年约 1.1 GB，比 TODO 按 22 B/行的估算小约 4 倍。
- **代价**：逐日请求使 at-time 的请求数是按月方案的 20 多倍；`.parts` 在月文件写成前要多占一份磁盘。按到期日拆分的回退没有真实触发过。
- **测试**：[test_thetadl_intraday.py](../../../../IB2/test/test_thetadl_intraday.py) 覆盖文件名往返、月文件等于逐日响应原样串接、周末不请求与节假日 `.nodata`、失败后只补缺的日子、`large` 按到期日拆、损坏片段缩小到单个行权价并写进 `.gaps.json`、at-time 与 oi 原样落盘、读取视图与时间窗 / DTE / 单边超集、`--plan` 估算与参数校验、spawn 子进程下载且两个槽同时在用、子进程里 denied 停止队列、Invalid session 重试后停止、默认数据根为 `data/extra` 的 hive 分区。
