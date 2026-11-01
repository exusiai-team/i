# Agent Note: option_eod、option_oi、ohlc_1m 改成一个标的一年一个文件，当年每月重写

Status: implemented

## Problem

2026-10-31 本机 `data/extra` 里，按"标的 × 月"存的小文件太多：

| 数据集 | 文件数 | 总体积 | 平均 |
|---|---|---|---|
| option_quote_1m | 5389 | 88 GB | 16 MB |
| option_eod | 5360 | 2.6 GB | 0.49 MB |
| option_oi | 5360 | 0.5 GB | 0.10 MB |
| ohlc_1m | 4920 | 1.7 GB | 0.34 MB |

后三类约 1.56 万个文件，平均不到 0.5 MB。`hf buckets sync` 每个文件都要比对一次（dry-run 每个数据集要列 5000 多个 skip），整个数据集的 `hive.scan` 列目录约 0.2 s，冷读开文件也按文件数付开销。

## Decision

- `hive.LAYOUT` 里 `option_eod`、`option_oi`、`ohlc_1m` 按年分区：`<数据集>/underlying=<SYM>/year=YYYY/`，没有 `month=` 一层。三者列在 `hive.COMPACT`。
- 文件名的时间标签是单月 `YYYYMM` 或连续月份区间 `YYYYMM-YYYYMM`（`hive.span` / `hive.tag`）。一个标的一年一个区间文件：走完的年份是 `_YYYY01-YYYY12`，当年是 `_YYYY01-<最后一个整月>`，每月下载完把新月份并进去重写一次（用户 2026-10-31 选定）。
- 下载器照旧按月请求、先写月文件；`Downloader.run` 结束时对本次写过的 COMPACT 年目录调 `hive.compact`，`futudata.download` 结束时也调。合并失败只告警、保留月文件，下次再并。
- `hive.compact(folder)`：同规格的连续月份按月份顺序原样拼接（polars `scan_parquet` → `concat` → `sink_parquet(maintain_order=True)`，zstd 19），逐个输入按行段切片核对逐值相同、总行数相同，才 `os.replace` 换上并删月文件和月 `.nodata`。整段没数据写区间 `.nodata`；月份不连续时各段分开拼，区间名不盖住没下的月；各月列类型不一致报 `ValueError` 不拼；被更长区间盖住的残留文件直接删。
- 读取：`thetadl._parse_name` / `_tag_span` 认区间标签，覆盖判断 `_cover` 与读取 `_subset` 本来按日期区间算，不改。`Job.done()` 认同目录同规格的区间文件；被别的超集覆盖仍由 `main` 的超集检查报告。`futudata.covered()` / `todo()` 认区间文件。
- `hive.audit` 对 COMPACT 数据集也检查：同目录只有一种规格，且同规格的区间不重叠（重叠时 `hive.scan` 会读到重复行）。
- `hive.py compact` 迁移旧布局：先 `hive.flatten` 把 `month=MM/` 里的文件搬到年目录，再合并。新代码读不了旧的月布局，代码与数据要一起换。
- `option_quote_1m`、`option_at` 仍按月。hive 单一入口、分区深度登记的其余规则不变，见[hive 单一入口](2026-10-20-ib2-data-hive-single-entry.md)。

## Alternatives considered

- **当年保留月文件、年底再合**：每月只上传新的一个月，重写量最小。用户选了每月重写：文件数始终最少，代价是每月重写、重传年初至今的文件（三类约 190 个，12 月时约 0.7 GB），写入合计约 1–2 分钟。
- **整个标的全历史一个文件**：文件数最少。否掉：每月要重写全历史（SPXW EOD 约 300 MB），桶的增量同步失去意义。
- **保持按月目录，只把月文件搬进年目录**：不改文件内容，最安全。否掉：文件数不变，问题没解决。
- **连 1 分钟报价一起合**：否掉：单文件平均已有 16 MB，合成年文件后每月要重写、重传 200 MB 以上。
- **合并时降低压缩级别**：zstd 3 比 19 写入快 25–90 倍。否掉：19 比 3 小 11–17%，读取一样快，写入每个文件只多 0.5–1 s；体积省下的是桶存储和每次传输。

## Consequences

- **收益**：三类文件 15,640 → 1,336（EOD 458、OI 458、K 线 420），体积略小（2519 → 2445 MB、495 → 493 MB、1594 → 1517 MB）。读取（同一机器，每项 3 次取最快）：

  | 场景 | 合并前 | 合并后 |
  |---|---|---|
  | SPXW EOD 读一天（`load_range`） | 0.006 s | 0.006 s |
  | IWM EOD 2020-01 → 2026-09（`load_cached`） | 0.156 s | 0.066 s |
  | QQQ K 线全段（`hive.scan`） | 0.027 s | 0.021 s |
  | 整个数据集计行（OI / K 线） | 0.21 / 0.20 s | 0.03 / 0.02 s |

- **代价**：每月下载后要重写当年的年文件；读一天也要打开整年的文件（实测没变慢）。旧代码读不了新布局：别的机器从桶上拉数据前要先更新代码；桶上旧的月文件要用户用 `--delete` 同步清掉。`scripts/engine` 的 EOD 缓存指纹随文件名变化，第一次回测重建一次。
- **迁移**：2026-10-31 先在硬链接副本上全量合并（11 分钟，写出 1,336 个区间文件，audit 0），抽样 10 个（每类最大的标的、COIN 2021、HOOD 2021、FB 2022、IBIT 2024 等上市或改名边界年、当年 2026）与原月文件拼接逐值相同，经用户同意后整目录换进 `data/extra`、删旧月文件。按用户要求只量代表性读取，不跑 bitcheck。
- **没改的探索脚本**：`sellput/explore/` 里直接按 `YYYYMM` 匹配文件名的（如 `i97/audit.py`、`futu1m/bench_local.py`）对历史年份找不到文件；`explore/` 不受目录规范约束，用到时再改。
- **验证**：`IB2/test` 下 `python -B -m unittest discover -s . -p "test_*.py"`（97 项），其中 `test_hive` 覆盖合并顺序、当年追加、跨空月不合、`.nodata`、残留清理、类型不一致、audit 重叠、flatten；`test_thetadl_pipeline` 覆盖两个月下载后只剩一个区间文件、再跑零请求；`test_futudata` 覆盖 `todo()` 跳过区间文件。
