# Agent Note: IB2 全部数据一个 hive 布局，读写只经 download/hive.py

Status: implemented

## Problem

#113 之前，`data/` 下有四套存放方式，读法也各自不同：
- `theta/raw/<SYM>/` 与 `extra/theta/raw/<SYM>/`：平铺，同一标的的多个规格（dte50 / dte60 / dte120、全天 / 尾盘）并存；
- `extra/<SYM>/`：平铺；
- `yf/`：`<T>`、`adj_`、`raw_`、`_ext` 前缀混在一个目录；
- `ib/`：按区间命名的文件。

`thetadl._sources`、`market`、`margin`、`yfdata` 和几十个 explore 脚本各自拼路径、各自 glob。

后果有三个：
- 改一次目录要改遍全库；
- 同一数据的子集与超集同时存在，bucket 里有 30,188 个文件、107 GB；
- 当年 / 当月块靠 `_partial` 加 `.progress.json` 水位续传，状态散落在数据目录里，也会被同步进 bucket。

## Decision

- **布局**：所有本地数据一律放在 `<根>/<数据集>/underlying=<SYM>/[year=YYYY/[month=MM/]]<原文件名>`。分区深度按数据集固定，在 `download/hive.py` 的 `LAYOUT` 里登记，有三种：
  - `month`：`option_eod`、`option_oi`、`option_quote_<iv>`、`option_at`、`ohlc_1m`；
  - `year`：`option_events`；
  - `sym`：`yf_daily`、`yf_adj`、`yf_raw`、`yf_<iv>`、`ib_<bar>`；
  - `ref/` 平铺（不经 LAYOUT）。stock_eod / index_eod 与 flat 深度已删，见 [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)。
- **两个根**：
  - `data/extra`（`paths.EXTRA`）：期权四类、`ohlc_1m`、`ref/` 与 HF bucket `extra/` 逐路径一致，`yf_*` 只在本机；
  - `data/local`（`paths.LOCAL`）：只留本机的数据（`ib_<bar>`），布局相同，读写时传 `root=LOCAL`。
  - `paths.py` 只定义 `IB2`、`DATA`、`EXTRA`、`LOCAL`、`ENV`。
- **唯一入口**：
  - 拼路径只用 `hive.path`，写只用 `hive.write`（原子写、zstd 19）。
  - 读用 `hive.scan(数据集, 标的, a, b)`：先按目录名剪出与 [a, b] 相交的分区，再 `scan_parquet(文件列表, hive_partitioning=True)`，分区键成列。它只剪分区、不过滤行。另有 `hive.read`（整表，不带分区键列）。
  - `thetadl._sources` 和 `market` 要按文件名挑规格、算内容指纹，用 `hive.dirs` / `hive.files`。
  - 业务代码 never 手写 `data/...` 路径或自己 glob（AGENTS 八规则 3）。
- **超集规则**：每个（数据集，标的）只放一个超集规格：dte 最大、时间窗最宽、call+put。更小的 dte 和单边由 `load_range` 在内存里过滤。
  - thetadl 发现分区里已有能推出整块的超集时，不下载子集；
  - `python download/hive.py audit` 检查同一分区是否混入两种规格。
- **只下整块**：thetadl 全部端点都按自然月出块（events 一个事件一块），未走完的当月、被 `--end` 截断的月不下。
  - 没有 `_partial`、覆盖水位、`--chunk`、`--out`。
  - 盘中端点的逐日分片（`.parts`）只是下载中的检查点，写完即删。
  - `.nodata` 和 `.gaps.json` 与数据同放在分区目录里。

## 迁移边界（已完成，2026-10-20 → 10-23）

- 期权三类：用硬链接原地建出 hive。被超集覆盖的子集共 10,560 个：核对了 8,100 个，19 个数值不同，按用户决定只信超集；其余直接删除。bucket 先上传新路径、逐路径核对，再删旧路径。
- `data/yf` 和 `data/ib` 的 51 个文件复制进 hive，大小与 SHA-256 全部相同，之后删除旧目录。`data/theta`（旧 slim 快照和免费档 raw）整个删除。
- 2026-10 的部分月、at-time、股票 / 指数 EOD、财报事件期权已删，本机现在没有。要用就按整月重下到对应数据集，下载前先问用户。

## Alternatives considered

- **未完成块放单独的暂存目录 `data/extra/_staging/<SYM>/`**：最强的理由是能保留当月数据的增量续传，同时 `hive.scan` 读不到半成品。用户否掉了（2026-10-23）："下载的数据整片区到 hive 里面"，多一个目录就多一套读写规则。现行做法是当月不下。
- **保留 `_partial` 和水位，只是放进分区目录**：改动最小。否掉的原因：`hive.scan` 的 `**/*.parquet` 会把区间文件、`_partial` 和整月文件一起读进来，出现重复行；同步 bucket 时也会把半成品传上去。
- **读一律用整个数据集 glob 再按 `underlying` 过滤**：写法最通用，polars 自己剪枝。实测（`sellput/explore/hive_paths/bench_scan.py`，IWM）不行：polars 每次先列出数据集下全部文件，单日读 13.5 → 214 ms，EOD 全段 116 → 199 ms。现行做法是带标的的 `scan` 先按目录剪枝；只有核对和探索才用整数据集 glob。
- **thetadl / market 也改成纯 `hive.scan`、删掉按文件名选源**：彻底统一。否掉的原因：`_sources` / `_cover` 要按文件名判断规格和覆盖区间，market 的缓存键要按文件算指纹。只列文件名比读进分区快，单日读只列 1 个目录（#114）。
- **只统一期权三类，yf / ib / theta raw 保持平铺**：迁移量小。用户否掉（2026-10-23）：要求"全部数据进 hive，读写统一调用 hive.py"。
- **股票 / 指数 EOD 继续按年切块**：请求少（全历史 5 次对 40 次，见 [stock-eod 按年切块](../../implemented/process/2026-09-30-thetadata-rpm0-stock-year-chunk.md)）。否掉的原因：当年块必须靠 `_partial` 加水位续传，与"只下整块"冲突。现在改为按月，与期权同一条规则。
- **IB K 线也放进 `data/extra`**：一个根最简单。用户要求放到别处（"起码不是 extra 里面"），所以设了 `data/local`。

## Consequences

- **收益**：
  - 改目录只改 `hive.LAYOUT` 和 `hive.path` 两处。
  - bucket 从 30,188 个文件、107 GB 收到 15,914 + 85 个文件，没有子集重复。
  - 数据目录里没有续传状态，本地与 bucket 可以逐路径比对。
  - 读一天 IWM 1 分钟报价走 `hive.scan`，耗时 3.4 ms。
  - 改前改后代表档 IWMWG60、VS15、SOXLF、QQQW、VS15M5X、NVDAWM 的 bitcheck，54 张表相同。
- **代价**：
  - 当月数据要等月份走完才能下载，研究最多晚一个月。`spec.DATA_END`（2026-09-23）在已下的整月之内，不受影响。
  - 股票 EOD 按月请求，次数是按年的 8 倍左右。
  - 股票 EOD 和财报事件期权目前本机没有：`sellput/margin.load_daily` 在 IB 日线以外的日期、`download=False` 时会报"原始缓存未覆盖"。
  - `hive.scan(数据集, 标的, a, b)` 只剪分区不过滤行，调用方必须自己按时间列过滤。读一天会读到整月文件的统计信息，行组下推靠调用方给出的条件。
- **测试**：
  - `IB2/test/test_hive.py`：LAYOUT 各深度的 path / write / scan、按窗口剪枝、audit；
  - `test_thetadl_*.py`：只下整月、hive 已有超集时不下子集、默认根为 `EXTRA`；
  - `scripts/tests/test_market.py`：日线从 `yf_daily` / `yf_raw` 读；
  - `sellput/test_sellput.py`：股票 EOD 只补缺的月；
  - `test_ibdata.py`：IB 路径在 `data/local`。

相关：
- [IB2 目录分三层](2026-09-28-ib2-layout-data-download-explore.md)：它的 data/ 按来源平铺部分被本篇取代；
- [ThetaData 保留原始响应](2026-09-30-thetadata-raw-storage-read-views.md)：原样保存、读时生成视图仍然成立，存放路径和 `_partial` 由本篇取代；
- [研究入口统一经 load_range](2026-09-30-thetadata-research-load-range.md)：块对齐与水位部分被本篇取代；
- [Value 按清单分批下载](../process/2026-10-08-theta-value-manifest-batches.md)。
