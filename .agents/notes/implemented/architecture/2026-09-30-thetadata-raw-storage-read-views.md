# Agent Note: ThetaData 保留 SDK 原始响应，研究视图只在读取时生成

Status: implemented

## Problem

用户明确要求重新下载 ThetaData 原始数据，不改动下载结果，调用时才按需选择。早先的下载器在落盘前删列、将 created 截成 date、
转换 expiration/right 并排序，还把从本地超集过滤出的子集写进 data/。这些文件无法还原已经丢弃的字段，不能充作原始下载。

同时，同一标的常有可以互相推出的重复下载：QQQ、SPY、IWM 同时有 call+put 的 eod_dte50 和 put_eod_dte45；SOXL、QQQ 同时有 put dte45 和 dte16。
小集合本可以从大集合过滤出来，却各自花了一个月约 24–27 秒下载。

## Decision

- **下载层只保存 `ThetaClient(dataframe_type='polars')` 返回的完整 DataFrame**：保留列序、类型、值、空值、行序，不做研究投影、排序、去重，也不落盘任何派生子集。
  这里的原始数据指 SDK 已解码响应，不是 gRPC 网络字节。
- **原始文件放在 `IB2/data/extra` 的 hive 分区里**（`paths.EXTRA`；期权 EOD 在 `option_eod/underlying=<SYM>/year=/month=/`，财报事件在 `option_events/`，布局见 [IB2 全部数据一个 hive 布局](2026-10-20-ib2-data-hive-single-entry.md)）。迁移前的 slim 快照不作为原始缓存回退（`_is_raw` 要求 schema 里有 `created` 或 `timestamp`）。
- **落盘格式是 Parquet，zstd level 19**（`thetadl.PARQUET`，2026-10-08 用户指定）：`_atomic_parquet` 的整表写和流式写都用它。
  压缩不改变列、类型、值和行序。盘中端点逐日分片 `.parts/` 是下载中的临时文件，用 zstd 1（`thetadl.PART`），不占下载子进程的 CPU，月文件写成即删。此前写的 polars 默认 zstd（level 3）文件，当时逐值比对后原地改写成 level 19。
- **研究视图只在读取时生成**：`load_range` / `load_cached` 在内存里把 created 转为 date、转换 expiration/right、按 DTE / right / 区间筛选并选研究列，
  绝不写回原始数据。`load_range(raw=True)` 返回请求范围内的完整供应商行；`download=False` 缺覆盖即报错；`load_cached` 读已有范围，允许历史缺口，不联网。
- **读取时复用原始超集**（`_parse_name` / `_superset` / `_cover` / `_subset`）：
  - 来源是该标的在目标区间相交的 hive 分区里（`hive.dirs`）按 thetadl 命名的文件。完整块按文件名的 YYYYMM 日期段（hive 分区里只有整月文件）；`.nodata` 表示该段确认无数据。
  - 超集条件：来源 right ⊇ 目标（put-eod 只有 P）；来源 max_dte 为空或 ≥ 目标（服务端按 `expiration − date` 天数 ≤ max_dte 过滤，含等号）；
    双方都没有 strike_range（它按每日 ATM 选行权价，不参与推导）。
    盘中端点（oi / at-time / quote）只在同端点内复用，另要求 interval、时点、strike_range 相同，quote 的时间窗包含目标时间窗，见[盘中子命令](../feature/2026-10-08-thetadata-intraday-endpoints.md)。
  - 拼接从块起点贪心选覆盖当前日期、延伸最远的来源，各段只负责互不重叠的日期；两段之间只隔周末时直接跨过。
  - 过滤只影响返回值：日期落在本段内、DTE ≤ 目标、right 属于目标（按原始 `right` 列筛）。
- **读取方**：`sellput/options.py`、`sellput/explore/opt/data.py`、`sellput/explore/_base.py` 和回测框架 `scripts/engine/market.py` 都经 `load_range` / `load_cached` 读 raw；`_base` 的 pickle 键带 `sdkraw`。
  日线不在此列，只读 hive `yf_daily`。
- 本地推导的空壳（`thetadl.derive()`、`--no-derive`）已删，见 [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)。

## Alternatives considered

- **保持 polars 默认压缩**：写得快。否掉：用户要求 zstd 19。2026-10-08 实测 level 19 小 13%–19%（SPY 1 分钟报价 5.68 → 4.94 B/行，RUTW 尾盘 3.74 → 3.03，IWM EOD 19.45 → 16.87），
  每百万行多约 1.5 秒写盘，相对每天 20 多秒的请求可以接受。

- **原地覆盖旧文件**：现有路径无需迁移。但下载失败或接口尚未改完时会混用两种不兼容格式，而且旧研究快照无法恢复（目录无 git），故当时采用独立的 raw 子目录。
- **下载前 slim、把过滤后的子集写进 data/**：下载和磁盘更省，`Job.done` 这类"已缓存"判断只看目标文件是否存在，调用方不必知道超集规则。
  但字段丢失、类型变更与子集落盘都和用户的原始数据要求直接冲突；超集规则集中在 `_sources` / `_cover` 里，读取侧复用一样不联网。
- **只在研究函数里做 put 从 call+put 派生**：改动小，能覆盖 sellput 的主要重复。否掉：同样的超集关系在 max_dte 大小、股票年文件与旧区间文件之间都存在，
  放在 thetadl 的读取层，所有入口都能受益。

## Consequences

- **收益**：完整原始字段可审计，不再丢供应商信息；多个研究共享同一原始超集而不保存派生子集。可从超集读出的块不联网：
  QQQ put dte45 一个月从下载 24–27 秒变成本地约 0.01 秒；现有缓存里这样复用的有 138 个月，与服务端下载逐值相等。
- **代价与已知上限**：完整字段更占磁盘。服务端历史修订可能让重下载与旧快照不同，不能为对齐旧回测改新数据。
  读取复用信任文件名：同名文件若被手工放进不完整的数据，会被当成完整来源。CLI 的 `done()` 只认同名目标文件；超集覆盖则由 `covered_through` 另判，分区里已有能推出整块的超集时 CLI 不下载目标块（hive 分区只放一个超集规格）。
- **重访条件**：要求保存 gRPC 原始字节、SDK 跨请求改变列类型、服务端改变 max_dte 的计算方式（例如改成交易日或不含等号），或需要验证 strike_range 的选取规则。

## Verification

- 离线：`python -B -m unittest discover -s IB2/test -p 'test_*.py'`（`test_thetadl_raw.py`、`test_thetadl_derive.py` 等）覆盖 SDK 额外列、空值、时区、非排序重复行、
  完整下载 / 分片逐值逐类型相等、视图与惰性扫描不改原始文件、损坏文件不被信任、超集只在内存复用不落盘、put 从 call+put 读出并与直接下载相等、非超集照常联网、
  重叠来源不重复取行、CLI 在 hive 已有超集时跳过子集。
- 真实数据（当时的核对）：QQQ 股票 2023-06 至 2023-12 重新取得的 SDK 原始响应（147 行、16 列）与落盘文件逐值、逐类型、逐行序一致；真实期权保留 20 列
  （symbol、created、last_trade、OHLC、count、交易所 / condition 字段等）。
- 重下载（当时）：清单来自 1,028 个旧文件 / 无数据标记，881 个请求块全部落盘、0 失败，138 个重复子集改为读取时复用；逐文件核对 SDK 逐值相等。四类接口严格离线读取成功：put 931,802 行、option 1,927,142 行、stock 832 行、event 422 行。股票 EOD 端点此后已删。
