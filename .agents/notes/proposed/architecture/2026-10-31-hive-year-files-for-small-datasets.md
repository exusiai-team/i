# Agent Note: option_eod、option_oi、ohlc_1m 改成一个标的一年一个文件，当年每月重写

Status: proposed

## Problem

2026-10-31 本机 `data/extra` 里，按"标的 × 月"存的小文件太多：

| 数据集 | 文件数 | 总体积 | 平均 |
|---|---|---|---|
| option_quote_1m | 5389 | 88 GB | 16 MB |
| option_eod | 5360 | 2.6 GB | 0.49 MB |
| option_oi | 5360 | 0.5 GB | 0.10 MB |
| ohlc_1m | 4920 | 1.7 GB | 0.34 MB |

后三类约 1.56 万个文件，平均不到 0.5 MB。`hf buckets sync` 每个文件都要比对一次（dry-run 每个数据集要列 5000 多个 skip），`hive.scan` 列目录、冷读开文件也按文件数付开销。

## Proposal

- `hive.LAYOUT` 里三类改成按年分区：`<数据集>/underlying=<SYM>/year=YYYY/`，去掉 `month=` 一层。
- 文件名的时间标签可以是单月 `YYYYMM`，也可以是连续月份区间 `YYYYMM-YYYYMM`。一个标的一年一个区间文件：走完的年份是 `_YYYY01-YYYY12`，当年是 `_YYYY01-<最后一个整月>`，每月下载完就把新月份并进去重写一次（用户 2026-10-31 选定）。
- 下载器照旧按月请求、先写月文件；`Downloader.run` 与 `futudata` 结束时对本次写过的年目录调 `hive.compact`，把同一规格的连续月份按月份顺序原样拼成区间文件，逐月切片核对与原文件逐值相同后，再删月文件和月 `.nodata`。整段都没数据时写区间 `.nodata`。
- `thetadl._parse_name` 认区间标签（覆盖判断 `_cover` 与读取 `_subset` 本来就按日期区间算），`Job.done()` 认被区间文件覆盖的月块；`futudata.todo` 也认区间文件。
- `hive.audit` 增加检查：同一目录同一规格的区间不能重叠（重叠时 `hive.scan` 会读到重复行）。
- `option_quote_1m` 不动：平均 16 MB 一个月，合成年文件后每月要重写、重传 200 MB 以上。

## Alternatives considered

- **当年保留月文件、年底再合**：每月只上传新的一个月，重写量最小。用户选了每月重写：文件数始终最少（约 1,400），代价是每月重写、重传年初至今的文件，12 月时约 0.7 GB。
- **整个标的全历史一个文件**：文件数最少。否掉：每月重写全历史（SPXW EOD 约 400 MB），桶的增量同步失去意义。
- **保持按月目录，只把月文件搬进年目录**：不改文件内容，最安全。否掉：文件数不变，问题没解决。
- **连 1 分钟报价一起合**：见上，单文件已经够大，合并只增加重写量。

## Acceptance criteria

- `IB2/test` 全部单测通过；新增 compact（拼接顺序、逐值核对、`.nodata`、当年追加、重叠清理）和 audit 用例。
- 在临时副本上对三类全量 compact，抽样核对（每类最大的几个文件加边界年份）逐值相同；`hive.py audit` 为 0。
- 代表性读取速度（用户 2026-10-31：只量代表性场景，不跑 bitcheck）：`load_range` 读 SPXW EOD 一天、`market._eod_chain` 冷建 IWM 链、`hive.scan('ohlc_1m', 'QQQ', 一个月)`，合并前后对比。

## Risks

- 只读一天也要打开整年的文件（SPXW EOD 一年约 60 MB）。变慢时按月写行组、靠日期统计跳过；仍慢就停下与用户商量。
- 迁移要删本机月文件、桶上要 `--delete` 旧文件：本机删除经用户确认，桶由用户自己同步。
- 下载器以外直接按 `YYYYMM` 匹配文件名的探索脚本（如 `sellput/explore/i97/audit.py`）会找不到历史年份；`explore/` 不受目录规范约束，不改。
