# Agent Note: ThetaData 下载换成 thetadatadx，经 tdxclient 还原成官方 SDK 原始格式，退役自写的 numba 解码

Status: implemented

## Problem

[2026-10-11 的决定](2026-10-11-thetadata-fast-decode-network-first.md) 用自写的 `download/thetadecode.py`（numba）替换官方 `thetadata` SDK 的逐值解码，解码从约 4 万行/秒提到约 80 万行/秒。
它绑定 SDK 的私有方法 `ThetaClient._convert_response_stream` 和 `_proto` 线格式，SDK 每次升级都要重新逐值核对；numba 依赖也要每台机器单独装。
用户 2026-11-30 定：这份代码维护不起，向第三方 Rust 客户端 thetadatadx（[ThetaDataDx](https://github.com/userFRM/ThetaDataDx)，Apache-2.0，PyPI `thetadatadx-py`）靠拢。

thetadatadx 的原始输出与官方 SDK 不同（2026-11-30 同一组请求逐列对照，脚本在 `IB2/temp/ib3dl/probe_schema.py`）：

- 时间是 `date`（YYYYMMDD 整数）+ `ms_of_day`，官方是 `Datetime(ms, America/New_York)`；
- `expiration` 是整数、`right` 是 `C` / `P`、整数列 Int32、`implied_volatility` 改名、列序不同；
- 价格没有官方解码的浮点尾差（官方 `5891 × 0.01 = 58.910000000000004`，它给 58.91）；
- 服务端"没有价格"（`price.type == 0`）它填 0.0，官方是 NaN；它的源码对价格列硬填 0，没有开关。

`data/extra` 里已有 86 GB 官方 SDK 下的原始文件，`load_range` 与研究代码都按官方列读；[原始存储契约](../architecture/2026-09-30-thetadata-raw-storage-read-views.md) 要求逐值保存 SDK 输出。直接换客户端会让同一分区混入两种格式。

## Decision

> 同日稍后，"落盘官方格式"一点被[原始文件改存原生格式](../architecture/2026-11-30-thetadata-native-raw-format.md)取代：现在 `Client` 默认原样返回原生格式，`to_official` 只在 `official=True` 时用于核对，下面的还原规则改在 `thetadl` 视图里用。换客户端、退役 thetadecode 的部分仍成立。
> 2026-12-01 [视图只认原生格式](../architecture/2026-12-01-thetadata-native-only-views.md)后 `to_official` 与 `official` 模式已删，下面的还原规则不再执行，留作"原生 0 与官方 NaN 怎么对应"的依据。

ThetaData 的联网只经 `IB2/download/tdxclient.py` 的 `Client`。它底下用 thetadatadx，方法名、参数、返回的列 / 类型 / 值与官方 SDK 相同，hive 里落盘的仍是官方原始格式。官方 SDK 与 `thetadecode.py`、`test_thetadecode.py` 一起退出下载路径。

### 还原规则（`tdxclient.to_official`，依据写在文件头）

- 时间：`date` + 美东毫秒拼回 `Datetime(ms, America/New_York)`；秋季重复钟点取较早一次，春季不存在的钟点为空。
- 价格与行权价：`round(x / 0.01) × 0.01`，与官方 `整数 × PRICE_TYPE_FACTORS[type]` 逐位相同；利率用 `× 0.0001`。Greeks 的 delta / IV 等小数位不固定，不还原（约三分之一差 1 ULP），它是新数据集，没有旧文件要对齐。
- NaN 按端点定，规则来自本地官方文件的全量统计：
  - 报价（1 分钟 / 1 秒 / at-time）与 trade_quote：价格 0 且同侧 size、exchange、condition 都为 0 → NaN。本地 QQQ / SPXW / AAPL / VIX 2020–24 的 61 万个 NaN 全部满足，满足的行里没有一行是真 0；这种行只出现在当天第一笔有效报价之前。
  - EOD：不还原。本地 AAPL / QQQ / SPXW / IWM 2020 / 23 / 26 的 EOD 没有 NaN，满足上条的 23 行全是真 0。
  - Greeks（没有 size 列）：bid、ask 同为 0 → NaN（330 / 330）。
- trade_quote 显式传 `use_time_based_trade_quote=False`：thetadatadx 默认 True，会返回另一种配对。

### 运行时契约

- thetadatadx 自己的重试关掉（`retry_max_attempts = 1`），重试、退避、断流快速重发仍由 `thetadl.Downloader` 按 `_kind` 做；`_kind` 增加它的异常类型名与驼峰 gRPC 码。
- 请求槽在请求返回时释放（转换在槽内，耗时可忽略）；原来"收完流就放槽"的 `_stream_received` 钩子删除。
- 同一账户只能有一个会话：thetadatadx 登录会让官方 SDK 会话失效（`Invalid session ID`），反之亦然。下载期间不开官方 SDK、`thetadatadx-mcp-server` 或别的客户端（写进 `IB2/AGENTS.md` 八.5）。
- 原始行序由服务端定，同一请求两次就可能不同（官方 SDK 自己也是），客户端不改行序；比对新旧下载要按天、按（合约, 时间）排序。

### 断线换新客户端（2026-11-30 晚，下载机经代理）

- 现象：代理侧重置 h2 连接（`transport error (connection_closed): ... connection reset`）后，thetadatadx 自己重连只剩 1 条 h2 连接，4 个请求挤一条，B0-5 吞吐从约 5.2 MB/s 掉到约 1.5 MB/s 近一小时、日志不报错；另一次重连后 0 条连接、请求挂住 3 分钟以上。重启进程即恢复 4 条连接。
- 做法：`tdxclient.Client` 的 `market_data` 换成替身 `_Guarded`：每次调用记下客户端代次，传输层断线（`tdxclient.broken`）时 `_reconnect` 新建 thetadatadx 客户端，原异常照抛，重试仍由 `thetadl.Downloader` 按 `_kind` 做。多个线程同时断线按代次只换一次；新建失败只告警、沿用旧客户端。新客户端登录会让旧会话失效，旧客户端上还在跑的请求随之报错重试，不另处理。
- 不做的：只靠下载机 monitor 的看门狗重启整个进程——最省事、不动下载代码，但最快 10 分钟才发现、还会打断 hf 同步，留作请求挂住（不报错）时的兜底；开 thetadatadx 自己的重试（`retry_max_attempts > 1`）——它在同一个客户端上重试，正是连接数没恢复的那条路；改用流式接收（`.stream`）——只省客户端组表的内存，不影响连接数与吞吐。
- 验证：`IB2/test/test_tdxclient.py` 新增 5 项（断线换新并照抛、多线程只换一次、非传输错误不换、新建失败告警、断线特征）。线上触发尚待观察，看 `queue.log` 里的 `tdxclient: 传输层断线，已换新客户端`。

## Alternatives considered

- **继续维护 thetadecode**：已逐值验证、比 thetadatadx 快慢相当（逐行权价 tick 98.9 万 vs 110.8 万行/秒，1 秒与 1 分钟打平），不用改格式。否掉：用户明确不再维护绑定 SDK 私有接口的自写解码；它的收益 thetadatadx 已经全部提供。
- **只让新数据集（trade_quote、1 秒、tick、Greeks）用 thetadatadx、原样存它的格式，旧四类留官方 SDK**：不用写还原层。否掉：两个客户端不能同时登录，下载器要分段轮流；仍要维护 thetadecode；两种原始格式长期并存。
- **全部换 thetadatadx、原样存它的格式**：最少代码。否掉：86 GB 旧文件与 `load_range` / 研究视图全部要改或重下，所有策略要 bitcheck；还原层实测能做到逐位相同，没必要承担这个代价。
- **用 thetadatadx 的本地 HTTP 服务（127.0.0.1:25503）拿保留空值的 CSV**：空值不丢。否掉：多一个常驻进程、多一遍 CSV 解析，速度优势没了；空值按上面的规则已能逐位还原。
- **用 thetadatadx 的 `bulk_fetch=auto` 按时间分片拉行权价通配**：tick 通配从 19 万提到 67 万行/秒。否掉：逐行权价请求本来就更快（约 100 万行/秒），1 秒报价的通配在服务端慢 100 倍，分片救不回来。

## Consequences

- **收益**：
  - 不再维护 numba 解码与 SDK 私有接口；thetadatadx 有 trade_quote、Greeks、日历、利率等全部端点，新数据集不用再写解码。
  - 落盘格式不变：2026-11-30 验收，新下载器重下 QQQ / IWM / SPXW / VIX 1 分钟、AAPL / RUTW EOD、SPY / QQQ OI 八个整月，与 `data/extra` 同月官方文件全部逐值相同（6 项行序也相同，IWM、SPXW 两项行序由服务端打乱，排序后相同）；日历 2020–26 逐值相同，12 个利率代号除服务端修订的最后两天外逐位相同。
  - 下载速度与原来相当（tick 快约 12%）。
- **代价**：
  - 依赖第三方非官方客户端（2026-11 时 32 星、0.10.0 版）。它改输出列、默认值或空值处理时，`to_official` 会抛缺列错误或静默产生差异。
  - NaN 规则与价格因子由本地官方文件统计得出，不另设升级后的整月重下核对（用户 2026-11-30 定）；输出列变了由 `to_official` 的缺列报错挡住。
  - Greeks 约三分之一的值与官方差 1 ULP，与将来若用官方 SDK 重下的结果不会逐位相同。
- **重访条件**：thetadatadx 停止维护时，回到官方 SDK（`thetadecode.py` 在 git 历史里）。

## Verification

- 离线：`python -B -m pytest IB2/test`（99 项，其中 `test_tdxclient.py` 10 项覆盖列序类型、尾差、NaN 按端点、DST、缺列报错、空表）。
- 联网：`IB2/temp/ib3dl/check_adapter.py`（同一请求与官方 SDK 落盘结果逐位比，9 类端点）、`accept.py`（整月重下与 `data/extra` 比）。临时目录不入库，数字记在本篇与 issue #10。

相关：[原始存储与读取视图](../architecture/2026-09-30-thetadata-raw-storage-read-views.md)、[按订阅档决定起点与请求槽数](2026-10-08-thetadata-tier-n-slots.md)、[FREE 单请求流水线](2026-09-29-thetadata-free-serial-pipeline.md)。
