# Agent Note: 升级 polars 2.0——按查询形状选引擎、分钟快照改单遍 as-of，回测结果逐值不变

Status: implemented

## Problem

polars 2.0.0（2026-10-06 发布）把 `LazyFrame.collect()` 的默认引擎改成了流式引擎。用户 2026-10-15 要升级，目标是"2.0 时代把复杂度 / 时间做优化，只抓主要矛盾"。判对错的标准是策略结果，即每个变体的 trades / equity 逐笔对得上，内部中间表的行序不管。

不改代码直接升级时，2026-10-15 在本机同一份缓存上实测：

- 回测结果不变。120 个变体 × (FULL, OOS, $1M) 的 trades / equity / events 共 1,080 张表，与 1.44.2 逐值相同；3 组 `gate.evaluate`（IWMWG60 对 IWMW、VS15 对 VS1、SOXLCW1 对 SOXLF）的判定、亮点和全部数字也逐字相同。
- 加载变慢 2–3 倍。`run VS15` 从 3.0 s 变成 8.1–9.1 s，`run IWMWG60` 从 1.9 s 变成 3.3–4.0 s。pyinstrument 显示变慢全在 `Market.load` 的 `collect`（0.69 s → 5.30 s）：EOD 链是几十个月文件各自 `scan` + 过滤后的 `concat`，流式引擎把它拆成 1,120 块，比内存引擎慢 6–10 倍（RUTW 全段 0.34 s → 2.7 s）。
- `scripts/bitcheck.py` 直接报错：`hash_rows` 的 `seed_1 / seed_2 / seed_3` 参数在 2.0 里删掉了。

## Decision

主环境 `.venv` 用 polars 2.0.0。代码按查询形状选引擎，规则行写在 `IB2/PERFORMANCE.md` 一，实测在 PERFORMANCE.md 三的第四轮。

- **几十个 `scan` 的 `concat`，每个文件各自过滤** → 显式 `collect(engine="in-memory")`。用在 `Market.load` 的 EOD 链：各文件并行读，过滤各自下推。
- **文件同构、过滤条件相同** → 合成一个 `pl.scan_parquet(文件列表)`，两个引擎都快。用在 `Market.load` 读分钟快照的月缓存文件，SPY 全段 0.21 s（流式 concat）降到 0.04 s。
- **单个大扫描 + `group_by`** → `collect(engine="streaming")`，按行组并行解码。用在分钟快照的构建：每个月调一次 `load_cached(a, z)`（`_snapshot_month`），月界写进原始时间列，下推仍然生效。
- **as-of 快照改单遍**（`engine.market.asof_snapshot_lazy`）：
  - 每行归到"第一个不早于它的目标时刻"所在的桶 b；
  - `group_by(合约, b)` 后用 `max_by("minute")` 取桶里最后一笔；
  - 再用 `int_ranges(b, 下一个有报价的 b)` + `explode` 把这笔报价铺到后面没有报价的时刻上；
  - 最后按 `_SNAP_ORDER` 排序落盘。

  (合约, 分钟) 在数据里唯一，所以结果与旧写法逐值相同。旧写法是每个时刻各做一遍 `filter → sort → group_by().last()`。`SNAP_CHUNK_DAYS` 删除；`SNAP_VERSION` 不升，因为文件内容不变。
- 按天的原始分钟缓存（`_raw_minutes`）已不存在：`minute_path` 现在直接对原始月文件按腿读（`_raw_day`），不建缓存，见 [PERFORMANCE.md](../../../../IB2/PERFORMANCE.md) 第七轮。
- **`bitcheck.frame_digest`** 改为 `hash_rows(seed=0)`，摘要算法版本 `VERSION` 升到 2。`hash_rows` 的值本身随 polars 版本变，所以 bitcheck 只能比同一环境下的两棵树；跨版本要落盘结果后用 `DataFrame.equals` 比。

本文所列改动在 1.44.2 下也能跑（`max_by`、`explode(empty_as_null=)`、`engine=`、`sink_parquet(row_group_size=)` 在 1.44 都有）。

### 性能对比（本机，同一份缓存，依次跑，2026-10-15）

| 负载 | 1.44.2 旧代码 | 2.0.0 旧代码 | 2.0.0 新代码 |
|---|---|---|---|
| `python -m scripts run IWMWG60` | 1.9 s / 0.69 GB | 3.3–4.0 s / 0.56 GB | 1.7–1.8 s / 0.76 GB |
| `python -m scripts run VS15` | 3.0 s / 1.60 GB | 8.1–9.1 s / 1.27 GB | 2.8–2.9 s / 1.81–1.87 GB |
| `python -m scripts run SOXLCW1` | 2.0–3.0 s / 0.34 GB | 2.1–3.0 s / 0.29 GB | — |
| 全部 120 变体 × 3 遍（4 进程） | 约 92 s | 约 92 s | — |
| EOD 链加载 RUTW 全段（单个 collect） | 0.30 s | 2.67 s | 0.34 s |
| 快照月文件读入 SPY 全段 | 0.06 s | 0.21 s | 0.04 s |
| 分钟快照建一个月 SPY 2026-04（4 个时刻） | 4.89 s / 2.63 GB | 7.5–8.0 s / 1.7–2.2 GB | **1.49 s / 1.71 GB** |
| 分钟快照建一个月 IWM 2025-09 | 2.29 s / 1.70 GB | 3.0–3.1 s | 0.89 s（整月流式，量的是 `get(arg_max)` 版；`max_by` 版没单独量 IWM） |

快照构建写法的对照（SPY 2026-04）：

| 写法 | 1.44.2 | 2.0 内存引擎 | 2.0 流式引擎 |
|---|---|---|---|
| 旧：逐天查询、每 5 天一 collect、每个时刻一遍 group_by | 4.89 s / 2.63 GB | 8.04 s / 2.23 GB | 7.52 s / 1.69 GB |
| 单遍 + 逐天查询，`get(arg_max)` | 2.13 s / 1.42 GB | 2.39 s / 1.80 GB | 6.11 s / 1.23 GB |
| 单遍 + 整月一次扫描，`get(arg_max)` | 6.60 s / 5.80 GB | 7.09 s / 5.74 GB | 1.74 s / 5.07 GB |
| 单遍 + 整月一次扫描，`sort_by().last()` | 6.72 s / 5.84 GB | — | 1.63 s / 5.08 GB |
| **单遍 + 整月一次扫描，`max_by`（现行）** | 6.61 s / 5.74 GB | — | **1.49 s / 1.71 GB** |

剖析 `evaluate VS15 对 VS1`（2.0 新代码，4.8 s）：回测回调占 2.65 s，其中 `weekday._open` 1.79 s、`put_greeks` / `implied_vol` 0.7–0.8 s；加载 1.23 s；scipy 导入 0.6 s。polars 不再是主要矛盾。

## Verification

改前改后都是在本机同一份缓存上依次跑，核对对象是策略结果，抽样不跑全量（用户 2026-10-15 要求）：

- 旧代码 + 2.0：120 个变体 × 3 遍共 1,080 张表，与 1.44 逐值相同；3 组 evaluate 的输出逐字相同。
- 新代码 + 2.0：抽 7 个变体（IWMWG60、IWMW、VS15、VS1、SOXLCW1、R15、QQQW）× 3 遍共 63 张表，与 1.44 旧代码的结果逐值相同。
- 分钟快照：新代码在临时目录重建了 12 组共 759 个月文件，与现有缓存逐文件 `equals`，全部相同。剩下的 SPY_1030-1330-1550、SPY_1330-1550 两组没有跑完（按要求停了）。
- 单测：`scripts/tests` 在 2.0 下 205 个全过，新增 `test_market.Asof.test_matches_brute_force`（单遍算法对逐时刻暴力参照）。`test/test_thetadl.py` 当时有 5 个 error，原因是 `tmp` fixture 找不到，与 polars 版本无关；该文件现已改成 `TestCase`，不再有这个问题。

## Alternatives considered

- **全局 `pl.Config.set_engine_affinity("in-memory")`，一切照旧**：一行改动，加载速度回到 1.44。否掉：快照构建正好是流式引擎最强的形状（整月单扫描 + `max_by`，比 1.44 最好的写法再快约 1.4 倍）。全局退回等于放弃 2.0 唯一的大收益，也不符合"向 2.0 靠拢"。
- **EOD 加载也改成单个 `scan_parquet(文件列表)`**：整段都要的文件并成一个扫描，首尾文件单独过滤，用流式引擎。实测 IWM / SPY / RUTW 0.32 / 0.70 / 0.74 s，内存引擎下更慢（0.61 / 1.92 / 2.20 s）。否掉：比现写法加内存引擎（0.18 / 0.31 / 0.34 s）慢一倍，代码还更复杂。
- **快照单遍算法用 `get(arg_max())` 或 `sort_by().last()`**：这是最直观的"组内按分钟取最后一行"，速度和 `max_by` 接近（1.6–1.7 s）。否掉：在流式引擎里会退回整表物化，峰值 5 GB，本机空闲约 6 GB，多进程时会爆内存。
- **快照单遍 + 逐天查询（保留旧的分块方式）**：1.44 下最快（2.1 s / 1.4 GB）。否掉：2.0 流式下几十个分支的 `concat` 不并行，要 6.1 s；内存引擎 2.4 s，仍比整月流式慢。
- **改用 bitcheck 跨版本核对**：工具现成。否掉：`hash_rows` 的值随版本变，跨版本摘要必然不同；改为两边落盘结果后用 `DataFrame.equals` 逐表比。

## Consequences

- **收益**：
  - 升级后回测、评估速度与 1.44 持平，没有退步；
  - 分钟快照每月构建快约 3.3 倍、峰值降约 35%，代码少了逐天拼计划和分块参数；
  - 快照月缓存的读入快约 1.5 倍；
  - bitcheck 在 2.0 下恢复可用。
- **代价**：
  - 2.0 内存引擎下加载的峰值比 1.44 高约 0.1–0.25 GB（VS15 1.60 → 1.81–1.87 GB）；
  - 全量快照重建时，单进程 RSS 会涨到约 4.7 GB（分配器留着内存）；
  - 改 polars 查询时必须看形状选引擎，不能信默认。
- **已发现的性能瓶颈**（已在 #107 逐项处理，见[回测性能第二阶段](2026-10-15-backtest-callback-perf-relax-bit-exact.md)）（pyinstrument，2.0 + 新代码；`evaluate VS15 对 VS1` 共 4.81 s、`run IWMWG60` 1.8 s；时间是 inclusive），按占比排：

  | # | 瓶颈 | 耗时 | 在哪 | 候选改法 |
  |---|---|---|---|---|
  | 1 | 开仓选腿 | `on_time` 2.35 s（49%），其中 `_open` 1.79 s | `plugin/weekday.py` `_open` → `_pick` → `_greeks` | 见 2、3 |
  | 2 | 链上 IV / Δ（60 步二分） | `put_greeks` 0.83 s，其中 `implied_vol` 0.68 s | `weekday.put_greeks` → `greeks.implied_vol` | 加载时对整段链一次向量化算好，算法和累加顺序不变以保证逐位相同 |
  | 3 | 平价远期 | `forward_from_cols` 0.29 s、`_expiry_forward_cols` 0.20 s | `greeks.py`、`weekday.py` | 与 2 一起预算 |
  | 4 | 加载 | `load_market` 1.23 s：EOD `collect` 0.65 s、`load_cached` 拼计划 0.31 s（`_sources` 列目录 0.15 s）、快照读入 0.18 s | `Market.load`、`thetadl.load_cached` | `_sources` 按进程 memo；EOD 链落一份已过滤的单块缓存 |
  | 5 | scipy.stats 导入 | 0.61–0.82 s，每次 `run` / `evaluate` 都付 | `evaluate/stats.py` 顶层导入，经 `gate` 被 `__main__` 带进来 | 移到用到的函数里导入 |
  | 6 | 限价 / 停损单的分钟路径 | IWMWG60 里 `minute_path` 0.46 s（25%） | `Market.minute_path` | 每单 1–2 ms，量大的档再考虑按 (标的, 天) memo |
  | 7 | 尾部预算与账本 | `tail_qty` 0.30 s、`quotes` 0.28 s、`end_of_day` 0.23 s、`submit` / `_exits` 各 0.20 s | `weekday.py`、`market.py`、`engine/backtest.py` | `tail_qty` 要再快得换 numpy 求和（不再逐位相同），暂不动 |
  | 8 | 已实现波动门槛与标的价 | `_spots` 0.18 s、`_start_day` 0.19 s、`_gate_rv` 0.18 s | `weekday.py` | 整段日线一次算好 RV 序列 |
  | 9 | 全部变体 × 3 遍 | 120 变体约 92 s（4 进程），没单独剖析 | `bitcheck` / 全量评估 | 先剖 vs15.py 一组，看 `view.cached` 跨变体命中率 |
  | 10 | 分钟快照全量重建 | 每组 13–82 s、全部约 10 分钟，单进程 RSS 涨到 4.7 GB | `_build_snapshots` | 只在原始数据更新后跑；要降内存就按月开子进程 |

- **还没做（todo）**：
  1. 上表 1–5 是下一轮的主要矛盾，需要单开 issue。
  2. 分钟快照剩下的 SPY_1030-1330-1550、SPY_1330-1550 两组没有核对，下次重建这两组时顺手比一次。
  3. 2.0 下 `download/` 的真实下载核对已在 2026-11-30 做过（polars 2.2.0，换成 thetadatadx 时八个整月与旧文件逐值相同，见[换成 thetadatadx](2026-11-30-thetadata-client-thetadatadx.md)）。
  4. 根目录 `requirements.txt` 的 `polars[pyarrow]` 没有锁版本；`polars_talib` 与 2.0 的兼容性没有验证。
  5. `test/test_thetadl.py` 的 `tmp` fixture 缺失，与本次无关；已另修（改成 `TestCase`）。
- 规则来由与早期实测见[高负载代码规范](2026-10-09-high-performance-code-rules.md)。
