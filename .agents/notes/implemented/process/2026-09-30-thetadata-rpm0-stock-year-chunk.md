# Agent Note: ThetaData FREE 默认不限速、stock-eod 按年切块；锁外解码经实测否决

Status: implemented

## Problem

[FREE 单请求流水线](2026-09-29-thetadata-free-serial-pipeline.md) 规定 FREE 在途请求为 1，但官网两页对频率限制的说法冲突，需要定下默认 RPM，并用真实下载而不是模拟 I/O 证明快慢。
用户是免费账户，要求在 FREE 全局并发 1 的规则内继续提速。

要回答两件事：官网到底有没有频率限制；一次请求的时间花在哪里，客户端还能省掉哪一段。

## Decision

### 官方依据

核对日期 2026-09-30（UTC），四页原文快照存于 [official_sources.json](../../../../IB2/sellput/explore/theta_benchmark/20260930/official_sources.json)。

- [Concurrent Requests](https://thetadata.net/docs/Articles/Data-And-Requests/Concurrent-Requests.html) 是专门讲请求配额的页面：写明请求"NOT rate-limited in any way"，只限并发；FREE / VALUE / STANDARD / PRO 为 1 / 2 / 4 / 8，按账户共享，不按资产类别叠加。超出并发的请求排队（默认队列 16，可配到 128），这一节描述的是 Terminal 的 REST API。
- [Subscriptions](https://thetadata.net/docs/Articles/Getting-Started/Subscriptions.html) 正文写免费档 20 次/分钟，表格写 30 reqs/min；同页还写"必须运行 Theta Terminal"，与 [Python SDK 入门](https://thetadata.net/docs/Python-Library/Getting-Started.html) 的"无需 Terminal、HTTPS 认证、gRPC 请求"矛盾。

采用更专门的并发页：thetadl.py 的 DEFAULT_RPM 为 0，request_slot 不在请求之间等待；网络并发仍由跨进程请求锁固定为 1。--rpm N 保留，用于主动降速。

### 在途请求始终为 1

一个请求的响应流被 SDK 完整读完、释放 request_slot 之后，下一个请求才发出。thetadl 从不向服务端队列预投第二个请求，这是 FREE 规则下的硬约束，不是待定的调优项；request_slot 的代码注释写明了这一点。只有升级付费档（VALUE 2 / STANDARD 4 / PRO 8）后，才另行设计账号级 N 槽调度。

### 切块默认值

DEFAULT_CHUNK 让 stock-eod 默认 --chunk year，option-eod 与 events 仍默认按月，文件名继续与 data.py 的缓存兼容。stock EOD 单次请求上限 365 个日历日，闰年多出的一天会单独请求一次。显式传 --chunk 时以用户为准。

年块文件名是 SYM_stock_eod_YYYYMMDD_YYYYMMDD.parquet，当年未走完的块写 _partial 并按水位补齐。CLI 的"已缓存"判断只认同名年块，不识别按月或按调用区间命名的股票文件；
`load_range` 则会在读取时复用这些原始文件（见 [ThetaData 原始存储](../architecture/2026-09-30-thetadata-raw-storage-read-views.md)）。

### 一次请求的时间构成（实测）

QQQ、max_dte 60、call+put。探针脚本与原始数据在 [theta_benchmark/20260930](../../../../IB2/sellput/explore/theta_benchmark/20260930/capture_raw.py) 目录。

- 服务端每行发一条 gRPC 消息，每条都是单独 zstd 压缩、重复携带表头的 DataTable。一周 36,164 行即 36,164 条消息、线上 9.9 MB；一个月 134,224 行、36.6 MB。
- 收流受服务端或网络限制，不受客户端限制：同一个一周请求，客户端 CPU 约 1.6 秒，墙钟 4.6–17.9 秒；首条消息延迟 0.7–2.2 秒。
- SDK 1.0.11 边收流边逐格用 Python 解码，一周约 1.0 秒 CPU，一个月约 4.0 秒，这段时间与等待网络重叠。

期权大批量下载的耗时因此由服务端推流速度决定，约 1–2.4 MB/s，同一请求的波动可达 ±50%。客户端能改的只有请求间的人为等待和请求个数；减少数据量只能靠 --max-dte 与 --right。

## Alternatives considered

- **默认保留 20 RPM**：订阅页正文明确写 20 次/分钟，默认保守能避开未知的服务端惩罚。否掉的原因：专门讲配额的页面写明不限频；实测 4 个股票短请求的中位数从 9.32 秒降到 1.33 秒，36 次不限速请求没有出现 429 或 RESOURCE_EXHAUSTED。对单次超过 3 秒的期权大请求，20 RPM 本来就几乎不造成等待。
- **锁内只收压缩字节，释放请求槽后在后台线程向量化解码**：SDK 在请求槽内逐格解码，理论上拖长了占槽时间。实现后，解码结果与 SDK 逐值相同，只取所需列时 CPU 少 1.6–2.3 倍。实测后撤回：
  - 16 对同一约 7 千行请求交替配对，占槽中位数 SDK 2.06 秒、锁外解码 1.69 秒，配对差中位数为 −0.10 秒，只有 7 对更快，没有可测差别。
  - 4 周期权的三方 A/B 中位数分别为 40.8 / 36.6 / 40.4 秒，差别落在波动之内。
  - 一个月数据的 Python 峰值内存 271 MB，SDK 为 79 MB。
  - 依赖 SDK 私有的 _convert_response_stream 与 protobuf 模块路径，SDK 升级时容易静默失效。

  原型、逐值等价测试与探针保留在 [fast_decode.py](../../../../IB2/sellput/explore/theta_benchmark/20260930/fast_decode.py) 同目录，不并入 thetadl.py。
- **向服务端队列预投第二个请求**：并发页说超出的请求会排队，预投能掩盖每次 0.7–2.2 秒的首包延迟，短请求可能接近翻倍。否掉的原因：用户明确要求 FREE 在途请求为 1；该队列是对 Terminal REST 的描述，SDK 直连 gRPC 时同时发两个请求的服务端行为没有验证。
- **调大 gRPC HTTP/2 窗口**：跨太平洋链路的往返时间长，窗口可能成为瓶颈。两轮交替实测：SDK 默认通道 17.9 / 4.65 秒，调参通道 7.6 / 12.6 秒，没有一致的方向，保留 SDK 默认通道。
- **stock-eod 继续按月**：请求更小，已按月下载的股票文件可以直接复用。否掉的原因：完整历史需要 40 次请求，按年只要 5 次；实测按年 11–17 秒、按月 26–29 秒，两种切法的数据逐值相同。

## Consequences

- **收益**：大量短请求（股票 EOD、财报事件）不再每 3 秒才发一个，4 个股票请求从 9.32 秒降到 1.33 秒；股票完整历史的请求数从 40 次降到 5 次，耗时约为原来的 40%–65%。两项都不改变数据：A/B 与切块对照都做了整表逐值比较。
- **代价与已知上限**：期权大批量下载的墙钟基本不变，上限是服务端推流速度，只有收紧 --max-dte 或 --right 才能缩短。默认不限速依赖并发页的说法；持续出现 429 或 RESOURCE_EXHAUSTED 时，先用 --rpm 20 下载，再重访本决定。新的 stock-eod 默认值会按年重下一次股票历史，约 5 次请求。
- **重访条件**：官网统一给出 FREE 频率限制；SDK 改成批量行推流或更换解码方式（重跑 slot_hold_probe.py 判断锁外解码是否变得有用）；升级付费档后需要账号级 N 槽调度。
- **部分被取代（2026-10-11）**：Value 档的盘中报价每条消息是一个合约的全天，解码成了瓶颈。现在 thetadl 用 numba 解码，收完流就放槽，见[换掉官方 SDK 的逐值解码](2026-10-11-thetadata-fast-decode-network-first.md)。本篇对 FREE EOD 小请求的实测结论不变。
- **部分被取代（2026-10-23）**：stock-eod 端点已删（日线只用 yf_daily），本篇按年切块的部分不再适用；FREE 默认不限速的结论仍成立。见 [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)。

## Verification

- 离线测试：`python -B -m unittest discover -s IB2/test -p 'test_*.py'`，其中 test_default_chunk_is_year_for_stock_and_month_for_options 检查默认切块。
- 真实 A/B：[benchmark_thetadl.py](../../../../IB2/test/benchmark_thetadl.py) 用同一 SDK 会话、每次独立空缓存、各轮轮换顺序，比较 baseline（20 RPM）、baseline-rpm0、candidate 三个变体。整表逐值相等，峰值在途请求为 1，缓存重跑 0 次请求。结果在 [live_ab2.json](../../../../IB2/sellput/explore/theta_benchmark/20260930/live_ab2.json)。
- 占槽配对探针：[slot_hold.json](../../../../IB2/sellput/explore/theta_benchmark/20260930/slot_hold.json)；解码逐值等价：同目录 test_fast_decode.py 5 项通过，decode_proto.py 用真实一周、一个月的数据与 SDK 输出逐值比较。
- 股票切块对照：[stock_chunk_live.json](../../../../IB2/sellput/explore/theta_benchmark/20260930/stock_chunk_live.json)，QQQ 2023-06-01 至 2026-09-28，两种切法各跑两轮，834 行数据相同。

相关：[研究入口统一经 load_range](../architecture/2026-09-30-thetadata-research-load-range.md)（sellput 的股票缓存依赖按年切块）、
[下载代码集中到 download/](../architecture/2026-09-30-ib2-download-folder.md)。

> 2026-10-23：stock-eod 按年切块已改为按月、只下整月（与期权同规则），见 [IB2 全部数据一个 hive 布局](../architecture/2026-10-20-ib2-data-hive-single-entry.md)；不限速部分仍按本篇。
