# Agent Note: sellput 研究入口统一经 thetadl.load_range 读 ThetaData 缓存

Status: implemented

## Problem

sellput 的两个研究函数曾各自管理 ThetaData 缓存，重复调用时会重复下载：

- `options.load_put_eod` 按自然月缓存 put EOD，但从不缓存未走完的当月。notebook 每调用一次都要重下一整月当月数据；SOXL max_dte 45 一次约 7.6 秒。
- 股票 EOD 缓存（`margin._theta_stock`，随股票 EOD 端点一并删除）用调用方传入的 start、end 给文件命名，并从 start 起每 365 天切一段。区间一换就再下一遍；区间包含今天时不缓存，每次都全量下载。
- 两处都直接 `write_parquet`，没有原子替换；会话崩溃留下的残文件，下次仍按"文件存在"当成缓存。

thetadl.py 当时已经有原子落盘、残文件识别、覆盖水位、分片续传和单请求锁，研究入口却没有用上。

## Decision

### load_range 是研究代码读 ThetaData 的唯一入口

[thetadl.load_range](../../../../IB2/download/thetadl.py) 接受端点、标的、任意 [start, end]，返回该区间的数据：

- 块对齐到自然月，所有端点一致（`plan_series`）。任意区间都落到同一批月文件，调用方的区间不进文件名；请求 3/5–3/31 也按整月 3/1–3/31 下载。
- 先从本地原始超集读（规则见 [ThetaData 原始存储](2026-09-30-thetadata-raw-storage-read-views.md)）；覆盖不到时把缺的月块交给 `Downloader`，
  沿用请求锁、原子写（盘中端点另有分片续传）。只下整月：美东昨天所在的未走完的当月不下，也就读不到；落盘位置与读写入口见 [IB2 全部数据一个 hive 布局](2026-10-20-ib2-data-hive-single-entry.md)。已覆盖时不创建客户端、不发请求。
- 最多取到美东昨天；订阅档历史起点（`FIRST`，free 为 2023-06-01，value 为 2020-01-01）之前、美东昨天之后的部分直接截掉，整段落在范围外时返回带列类型的空表，也不联网。
- 任何块下载失败都抛 `RuntimeError`，不返回缺块的数据；`download=False` 时缺覆盖抛 `FileNotFoundError`。
- 只认 SDK 原始文件（`_is_raw`：schema 含 `created` 或 `timestamp` 列）；迁移前的 slim 文件和损坏文件不复用。

### put-eod 端点

thetadl 的 put-eod 请求 right=put，原始文件保留 `right` 列，研究视图去掉它；文件名 `SYM_put_eod_dteN_YYYYMM.parquet`。
任务参数只含 max_dte，所以 CLI 的 put-eod 与 `options.load_put_eod` 写出的块可以互认。CLI 使用 put-eod 时必须给 `--max-dte`，
不接受 `--strike-range` 或 `--right`，因为文件名不区分这两项。

### 研究函数只做薄封装

- `options.load_put_eod` 调用 `load_range("put-eod", ..., {"max_dte": N})`，再按 date、expiration、strike 排序。
- 日线不经 `load_range`：`margin.load_daily` 只读 hive `yf_daily`（经 `yfdata.daily` 还原拆股），`download=True` 先经 `yfdata.yf_daily` 刷新；股票 EOD 端点与 `margin._theta_stock` 已删，见 [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)。
- 预下载用 thetadl 的 put-eod / option-eod 命令（见 IB2/AGENTS.md），研究函数本身不需要预下载。
- 固定区间的只读回测（`sellput/explore/_base.py`）用 `load_range(..., download=False)`，不联网。

## Alternatives considered

- **只给 options.py 补当月缓存，margin 保持原样**：改动最小，能消掉最贵的一项重复下载（当月 put）。否掉的原因：margin 按区间命名的问题依旧；
  两个模块会各写一套覆盖判断与原子写，和 thetadl 已测试的实现重复。
- **研究函数直接调用 Downloader，自己拼 Job 与文件名**：不用在 thetadl 新增函数。否掉的原因：块对齐、覆盖判断、空结果的列类型，
  每个调用方都得重写一遍，而且这些是最容易写错的地方。
- **股票继续按调用区间缓存，把缓存键从文件名挪进索引文件**（股票 EOD 端点已删，此条与下一条仅作记录）：旧文件仍可复用。否掉的原因：多一个索引文件要维护一致性；文件名本身就能当区间索引。
- **只认年文件，旧区间文件一律重下**：逻辑最简单。否掉的原因：只读缓存的回测会在离线或下载会话占用时失败，而旧文件本来就完整。

## Consequences

- **收益**：同一区间或其子区间重复调用不再联网。SOXL put 完整历史的重复调用（当时实测）从每次 7.6 秒、1 次请求降到 0.09 秒、0 次请求；
  股票换区间（该端点已删）从 3–4 秒、1–2 次请求降到约 0 秒、0 次请求。研究入口也获得了原子写、残文件识别和失败即报错。
- **代价与已知上限**：研究函数不取美东当天收盘后的 EOD，最多到美东昨天，且未走完的当月读不到（只下整月）。读取复用相信文件名里的区间是完整的。
- **重访条件**：研究代码需要当天 EOD；或者 put 研究需要 strike_range 过滤（这时要把它编进文件名和任务参数）。

## Verification

- 离线：`IB2/test/test_thetadl_pipeline.py` 的 `test_option_eod_is_monthly_in_hive`（按自然月、只下整月、读半个月也整月请求、之后离线可读）、`test_load_range_empty_ranges_do_not_authenticate`（空区间不认证）、
  `test_load_range_raises_instead_of_returning_partial_data`（失败抛错）；`IB2/test/test_thetadl_derive.py` 覆盖从超集读出 put 视图不联网。
- 真实缓存只读冒烟（当时，禁止创建客户端）：`margin.load_daily` 读取 QQQ、IWM、NVDA、SOXL 的 2023-06-01 至 2026-09-24 各 832 行；
  在 SOXL 缓存的临时副本上跑真实账户，put 和股票结果都与旧路径逐值相等（当时的脚本与结果文件已删）。
