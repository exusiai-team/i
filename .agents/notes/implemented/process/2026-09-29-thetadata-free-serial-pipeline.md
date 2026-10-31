# Agent Note: ThetaData FREE 下载统一走 thetadl.py——单请求流水线、共享请求锁、原子落盘与增量续传

Status: implemented

## Problem

期权研究要下 SPXW、VIX、IWM、SPY、TLT、GLD 等标的约 40 个月的 call+put EOD 盘口，外加约 1200 个财报事件，全部来自 ThetaData 免费档。
免费档的限制（2026-09-28 用 `sellput/explore/opt/probe.py`、`probe2.py` 实测）：

- **可以取**：期权 EOD，2023-06-01 起，call 和 put 都有；SPXW、VIX 期权。
- **取不到**：SPX（AM 结算的月度期权）返回 NoData；greeks、OI、1-min 盘口、2023-06 以前的期权、指数 EOD 历史、2 年以前的股票 EOD 返回 `PERMISSION_DENIED`。
- **速度与并发**：同一时刻只能有一个会话、一个在途请求。SPXW 一个月（dte60，call+put）单次请求 30–70 秒，瓶颈在服务端。
  RUTW 实测（同一会话、整月、call+put）：`--max-dte 50` 每月 30–45 秒（9–12 万行）；`--max-dte 7` 每月约 27 秒（4–5 万行），是最有效的提速；
  `--max-dte 7 --strike-range 60` 反而要 92 秒（3 万行）——服务端的行权价过滤本身更慢。

最初的下载方式（`opt/data.download` + `dl_run.py`、`earn_dl.py`）出过两次事故：一次内存耗尽导致会话崩溃
（见[回测多进程撑爆内存](2026-10-09-high-performance-code-rules.md)），`VIX_eod_dte120_202502.parquet` 留成 0 字节，
旧逻辑只看文件是否存在，把它当成已缓存；没有会话锁，调整下载顺序只能手动杀进程。
之后的多 worker 版本把多个完整下载任务一起发出去，启动间隔不能保证在途请求数为 1；换 cache 目录也会换进程锁；
每次重跑当月都会请求已下载日期；一个大请求二分后中途失败会丢掉成功子区间；队列和研究函数各有一套限速。

## Decision

所有 ThetaData 下载走 [`IB2/download/thetadl.py`](../../../../IB2/download/thetadl.py)（端点 option-eod / put-eod / events 等期权端点；stock-eod 已删，见 [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)），
财报事件由 [download/earn.py](../../../../IB2/download/earn.py) 调用 `plan_events` + `Downloader`；研究代码经 `load_range` / `load_cached` 读取
（见[研究入口统一](../architecture/2026-09-30-thetadata-research-load-range.md)）。代码位置见[下载代码集中到 download/](../architecture/2026-09-30-ib2-download-folder.md)，
落盘格式见 [ThetaData 原始存储](../architecture/2026-09-30-thetadata-raw-storage-read-views.md)。

### 官方依据

- [并发限制](https://thetadata.net/docs/Articles/Data-And-Requests/Concurrent-Requests.html)：FREE / VALUE / STANDARD / PRO 分别为 1 / 2 / 4 / 8，按账户共享，不按端点或资产类别叠加；该页说明没有请求频率限制。
- [订阅说明](https://thetadata.net/docs/Articles/Getting-Started/Subscriptions.html) 正文写免费档 20 次/分钟、表格写 30 次/分钟，与并发页冲突。
  采用更专门的并发页：`DEFAULT_RPM = 0`，`request_slot` 不在请求之间等待，网络并发仍由跨进程请求槽固定；`--rpm N` 保留，用于主动降速。官网核对日期 2026-09-30。
  该页的排队说明（超出并发的请求排队，默认队列 16）描述的是 Terminal 的 REST API，不是 SDK 直连 gRPC。
- [Python SDK 入门](https://thetadata.net/docs/Python-Library/Getting-Started.html)：SDK 通过 HTTPS 认证、gRPC 请求，直接返回 Polars，无需 Theta Terminal。

### 请求与流水线

2026-10-31 起请求锁换成进程内信号量，`--rpm` 已删除，跨进程只剩会话锁，见[单进程线程池](../architecture/2026-10-31-thetadl-single-process-thread-pool.md)。

- **请求锁**：`request_slot` 在本机临时目录持有固定路径的 OS 文件锁（Windows msvcrt，POSIX flock；付费档扩成 N 个槽 `%TEMP%/thetadata-request.<i>.lock`，见[按订阅档决定起点与请求槽数](2026-10-08-thetadata-tier-n-slots.md)），
  请求开始前获取，直到 SDK 完整消费响应流才释放。锁与 cache、symbol、端点无关；进程异常退出由 OS 释放，锁文件保留以避免删除再创建的竞态。
  `--rpm N` 时下次开始时间存在 `%TEMP%/thetadata-request.lock`，不同入口共用一套配额。多台机器或未调用 `request_slot` 的程序不在控制范围内。
- **会话锁**：`SingleSession` 在 `data/extra/.thetadl.lock`（`paths.EXTRA`，不随 `--cache` 改变）持有非阻塞 OS 文件锁，
  第二个下载进程直接退出；锁文件一直存在，文件存在不说明有下载在跑。`make_client` 复用一个同步 Polars 客户端。
- **网络生产者**：免费档一个网络线程（付费档 N 个，同上），一个后台线程写盘。`--workers` 默认 `槽数 × OVERSUB`（`OVERSUB = 2`，免费档即 2），表示最多这么多个在途结果，不是这么多个网络请求；设为 1 是串行基线。
- **错误分类（`_kind`）**：NoData 写 `.nodata` 标记，下次不再请求；`PERMISSION_DENIED` / 认证错误停止剩余队列；
  UNAVAILABLE、DEADLINE、RESOURCE_EXHAUSTED、429、断线等瞬时错误按 `min(60, 5·2^n)` 秒退避、默认重试 4 次，识别 HTTP `Retry-After`；
  服务端报请求太大时二分日期区间并记住本轮任务的块长，减少随后月份反复探测。
- **周末段不请求**：区间不足 7 天且全是周六、周日时视为无数据，不占请求槽（计入 `skipped`）；节假日仍请求一次。

### 缓存与恢复

- **命名与位置**：只下整月（events 一事件一块），直接写进 hive 分区，路径只经 `hive.path`，见 [IB2 全部数据一个 hive 布局](../architecture/2026-10-20-ib2-data-hive-single-entry.md)。
  期权按月 `<SYM>_eod_dte<N>_<YYYYMM>.parquet`，带 `--strike-range` 的写 `<SYM>_eod_sr<N>_dte<N>_…`，put 为 `<SYM>_put_eod_dte<N>_<YYYYMM>`。
- **已缓存的判定**：文件是 SDK 原始响应（schema 含 `created` 列，`_is_raw`）或有 `.nodata` 标记。0 字节残文件和迁移前的 slim 文件都不算，会重下。
- **原子落盘**：整块先写临时文件再 `os.replace`，写盘失败保留之前的数据。
- **当月不下**：未走完的当月、被 `--end` 截断的月不请求，所以没有 `_partial` 文件，也没有 `progress.json` 水位；分区目录里没有续传状态。
- **任务身份忽略默认参数**：`Job.identity` 经过 `_norm`，去掉值为 None 的参数和 `right='both'`，换入口写法不同但数据相同的任务算同一个。
- **分片检查点**：服务端报请求太大而二分时，成功的叶子落在按任务身份隔离的 `.parts` 目录；盘中端点逐日请求，每天一个 `.parts` 分片。
  失败保留、整块组装写入后清理，再次执行复用已有分片。
- **调度**：因为分片能续传，调整下载顺序只需停掉进程再按新顺序重启。`--plan` 只列出缺哪些块，不联网；缓存全部命中时不创建认证客户端。

## Alternatives considered

- **默认保留 20 RPM**：订阅页正文明确写 20 次/分钟，默认保守能避开未知的服务端惩罚。否掉：专门讲配额的并发页写明不限频；实测 4 个股票短请求的中位数从 9.32 秒降到 1.33 秒，36 次不限速请求没有出现 429 或 RESOURCE_EXHAUSTED。对单次超过 3 秒的期权大请求，20 RPM 本来就几乎不造成等待。
- **锁内只收压缩字节，释放请求槽后在后台线程向量化解码**：SDK 在请求槽内逐格解码，理论上拖长了占槽时间。实现后解码结果与 SDK 逐值相同，只取所需列时 CPU 少 1.6–2.3 倍。实测后撤回：
  - 16 对同一约 7 千行请求交替配对，占槽中位数 SDK 2.06 秒、锁外解码 1.69 秒，配对差中位数 −0.10 秒，只有 7 对更快，没有可测差别；
  - 4 周期权的三方 A/B 中位数分别为 40.8 / 36.6 / 40.4 秒，落在波动之内；
  - 一个月数据的 Python 峰值内存 271 MB，SDK 为 79 MB；
  - 依赖 SDK 私有的 `_convert_response_stream` 与 protobuf 模块路径，SDK 升级时容易静默失效。

  这个结论只对 FREE 的 EOD 小请求成立；Value 档盘中报价每条消息是一个合约的全天，解码成了瓶颈，由 [换掉官方 SDK 的逐值解码](2026-10-11-thetadata-fast-decode-network-first.md) 接管。
- **向服务端队列预投第二个请求**：并发页说超出的请求会排队，预投能掩盖每次 0.7–2.2 秒的首包延迟，短请求可能接近翻倍。否掉：FREE 在途请求为 1 是硬约束；该队列是对 Terminal REST 的描述，SDK 直连 gRPC 时同时发两个请求的服务端行为没有验证。
- **调大 gRPC HTTP/2 窗口**：跨太平洋链路往返时间长，窗口可能是瓶颈。两轮交替实测，SDK 默认通道 17.9 / 4.65 秒，调参通道 7.6 / 12.6 秒，没有一致的方向，保留默认通道。
- **照搬 asyncio/httpx 并发示例**：REST 官方示例清晰，适合多个符号异步请求。但本项目使用同步 gRPC SDK、无 Terminal；
  切换 REST 会改变认证和部署要求，也不能把免费并发提高到 2。
- **多个下载线程再加启动间隔**：修改少，网络与 CPU 可能重叠。但启动间隔约束不了耗时几十秒的在途请求数，也让客户端线程安全成了隐含前提。
  免费档服务端只有 1 个线程，并发只会排队。
- **当月数据：`_partial` 加覆盖水位增量续传**：最强的理由是当月反复执行时只请求水位之后的日期，不重复下载。
  否掉：半成品和整月文件同在分区里会被 `hive.scan` 读成重复行，状态文件也会被同步进 bucket；现行做法是当月不下，见 [hive 单入口](../architecture/2026-10-20-ib2-data-hive-single-entry.md)。
- **整月 partial 每次覆盖**：状态最少，也方便拿到历史修订。但在当月反复执行会重复下载同一批数据。
- **用 `strike_range` 少要数据**：理论上是最大的提速手段。否掉：它保留哪些行权价没验证过，可能丢掉远端保护腿或崩盘时变成价内的腿；
  RUTW 实测它还更慢。只作为选项，文件名单独隔开；要提速就按研究需要收紧 `--max-dte`。
- **一次请求一整年期权**：请求数少，但服务端耗时随行数增长，期权仍按月；需要时用 `--chunk quarter/year`，太大会自动二分。
- **用 option_list_expirations 或交易日历剪掉必然无数据的月份与节假日**：能省掉上市前的 NoData 请求。
  否掉：一次 NoData 约 0.5 秒，只影响首次下载的新标的；维护日历的复杂度大于收益。周末规则不需要日历。

## Consequences

- **收益**：本机协作下载的在途请求严格为 1，连接复用，不重发已下载日期；下载可以随时停、随时重排，不会把残文件当成已缓存；网络等待与写盘重叠。
- **代价与已知上限**：耗时仍取决于服务端推流速度，免费额度没有增加。期权大批量下载的耗时由服务端推流速度决定（约 1–2.4 MB/s，同一请求波动可达 ±50%；服务端每行一条 gRPC 消息、各自 zstd 压缩，QQQ 一个月 13.4 万行线上约 36.6 MB），
  客户端能改的只有请求间的人为等待和请求个数，减少数据量靠收紧 `--max-dte` 与 `--right`。默认不限速依赖并发页的说法；持续出现 429 或 RESOURCE_EXHAUSTED 时，先用 `--rpm 20` 下载，再重访本决定。当月数据要等月份走完才能下，研究最多晚一个月；
  失败分片在恢复完成前占磁盘。锁不控制其他机器和未接入 `request_slot` 的程序。
- **重访条件**：官网统一给出 FREE 频率限制；SDK 改成批量行推流或更换解码方式；升级付费档后的 N 槽调度与按档位的起点已落地，见[按订阅档决定起点与请求槽数](2026-10-08-thetadata-tier-n-slots.md)。
  SDK 的 gRPC 等待时间由 SDK 决定，没有用线程超时伪装取消仍在服务器执行的请求。

## Verification

- 离线：`python -B -m unittest discover -s IB2/test -p 'test_*.py'`。`test_thetadl.py`、`test_thetadl_pipeline.py` 用假客户端覆盖：
  两个独立进程和多个线程共用请求槽时峰值在途请求为 1、持久限速、异常释放、无缓存认证、断点分片、磁盘错误、
  权限拒绝、Retry-After、重复任务、太大就二分、`.nodata`、events 模式、只下整月写进 hive、已有超集不下子集、第二个会话被拒。
- 真实免费账户冒烟（当时含股票 EOD，该端点已删）：QQQ 2026-09-25，期权 EOD max_dte=7 call+put 2,384 行；重复执行 0 次网络请求。
- 用法（在 `IB2/` 目录）：`python -B download/thetadl.py option-eod QQQ --max-dte 60 --plan`，去掉 `--plan` 即下载；需要主动降速时加 `--rpm 20`。
