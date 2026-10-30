# Agent Note: IB2 高负载代码规范——惰性读、过滤下推、分块流式、去掉 O(次数 × 行数) 循环，改写必须逐位核对

Status: implemented

## Problem

2026-10-09 为了把 SPY 分钟报价并进[实盘口径 L](2026-10-09-exploration-objective-calmar-gate.md)，要在本机从原始分钟报价重建盘中研究缓存。原链路有几个问题：

- `iq.prep` 每个 SPY 月要把整月原始报价（2,838 万行、13 列）读进内存，再过滤到 1,100 万行，单进程峰值约 4 GB；而本机空闲内存只有约 6 GB。
- `iq.Day` 每取一天，都要对整个月过滤一次，也就是 O(天数 × 行数)；逐个合约在 Python 里循环填数组；每个进程还用 `lru_cache(maxsize=8)` 缓存 8 个整月。
- `isig.py` 每天固定算 36 个分钟点，可 L 只用得到 13:30 和 15:50 两个。

用户要求两件事：这类构建先从算法上降复杂度、提速、不爆内存；同时把做法写进规范，让现有和以后的代码都照着做。

## Decision

规则现写在 `IB2/PERFORMANCE.md`（2026-10-10 从 `IB2/AGENTS.md` 拆出；触发 → 必须 → 不要），这里只记来由和旧链上的实测；`IB2/scripts` 框架的两轮实测见 PERFORMANCE.md 三与[统一回测框架](../architecture/2026-10-10-ib2-scripts-unified-backtest-framework.md)。要点：

- **先剖析**：统一用 pyinstrument（本机 5.1.3，已在 `requirements.txt`），按调用树里最大的几块下手，改完再剖一遍（用户 2026-10-09 指定）。
- **先查文档**：写或改 polars 代码前，先确认当前版本（本机 2026-10-15 起 2.0.0，默认流式引擎，按查询形状选引擎见 [polars 2.0 升级](2026-10-15-polars-2-engine-by-query-shape.md)）、查 docs.pola.rs，优先用现成的惰性 / 流式接口，再用 `explain()` 确认过滤确实下推了。
- **惰性读、过滤下推**：`thetadl.load_cached(..., lazy=True)` 返回不排序的研究视图 LazyFrame。研究视图函数（`_slim_*`）有 `sort` 开关，因为排序会挡住下推。外部映射用 `replace_strict` 变成列，不用 join，这样过滤只依赖本表的列，才能推到读文件那一步。日期过滤写成原始时间列的上下界（`thetadl._day_between`），不先取 `.dt.date()`。
- **分块 + 流式**：数据上 GB 时按时间分块，块内 `collect(engine="streaming")`。块的大小做成参数（`IQ_CHUNK_DAYS`），并写明实测的时间和内存曲线。
- **索引代替重复扫描**：先 `partition_by` 或建 dict，再在循环里取；按组循环改成"算一次分组边界 + 一次性写入二维数组 / 切片"；反复查询的派生结构在构建时预计算或按键 memo（有上限）。
- **只建要用的维度**：用环境变量收窄（`ISIG_MINS`、`S9_ENTRIES`），不设时仍是全量；大面板存成列式、按键惰性读（`ab_xasset/panel_io.py`），消费方只装用到的格子。
- **数值热点**：逐元素的数值迭代（IV 二分）把不变量提到循环外、大数组分块交给线程（ufunc 放开 GIL）；热循环里不调 `scipy.stats` 分布对象，直接写同一公式。
- **多进程预算**：先改算法，再加进程；进程数 × 每进程常驻内存不能超过空闲内存。
- **改写必须核对**：改前改后的输出逐位比较，并报告耗时和峰值 RSS。

### 第一轮实测（本机，2026-10-09）

| 改动 | 改前 | 改后 | 输出 |
|---|---|---|---|
| `iq.prep` SPY 2025-04（1,097 万行） | 8–11 s，单进程约 3.7–4 GB | 3.6 s，峰值增量 1.9 GB（7 天一块） | 与原缓存逐位一致 |
| 同上，块大小 1 / 7 / 31 天 | | 7.7 s / 1.3 GB；3.6 s / 1.9 GB；2.5 s / 3.2 GB | 都一致 |
| 整月 `sink_parquet`（流式写盘） | | 1.9 s / 3.3 GB | 一致；峰值来自解码整月原始列，写盘方式改变不了 |
| `iq.Day`（3 个交易日） | 缓存后 27–47 ms | 7–12 ms | 合约键、bid / ask 矩阵、链与 Δ 全部一致 |
| `isig.py`（L 只要 13:30 / 15:50） | 每天 36 个分钟点 | 2 个，全段 10 s | — |
| 整条 L 重建（IWM、SPY 分钟缓存 → s15） | — | 约 3 分钟 | `s15` 的 `eod` 行逐位复现原 L 榜 |

`thetadl.load_cached` 的立即读取路径（option-eod、put-eod、option-quote）在改动前后逐位一致；惰性读取的结果排序后，也与旧版一致。

### 第二轮：盘点的 6 个高负载点（2026-10-09，分支 `perf/high-load-six`）

每条都在 `sellput/explore/_perf/` 写临时核对脚本，先存改前输出，再与改后逐位比较（DataFrame `equals`；dict 逐键比较键序、类型、`np.array_equal(equal_nan=True)`），用完删除。

| # | 改动 | 改前 | 改后 | 核对 |
|---|---|---|---|---|
| 1 | 长 EOD 路径面板改列式：`panel_<SYM>[_x].parquet`，`panel_io.Panel` 按 (wd, H, Δ, 宽) 惰性读、读过的格子留在进程里；旧 pickle 第一次读时就地转 | `unified` 20 档单进程 6 s / 峰值 2.09 GB（14 进程约 29 GB）；`s15_lbasis` 8 s / 2.18 GB；整份 pickle 1.2–2.0 s | 1 s / 0.38 GB（14 进程约 5 GB）；2 s / 0.48 GB；每格 4–7 ms | 长面板 IWM / SPY / RUTW 与免费档 IWM / SPY / NVDA 共 2,452 格，格子顺序、开仓日顺序、字段顺序、类型、值全同；`unified` 20 档指标、`s15_lbasis.csv` / `s15_tail.csv` 逐位相同 |
| 2 | `thetadl._day_between`：日期过滤写成时间列对零点的上下界，零点按 `_day` 口径换到列的时区；不带时区的列（单测构造的）退回原表达式 | SPY 单日全列扫描 0.015 s | 0.008 s | 当时 8 个读取用例（put-eod / stock-eod（该端点已删）/ option-eod / option-oi / option-quote 单日、整月、15:50）逐位相同 |
| 3 | `thetadl._schema`：parquet schema 按 (路径, mtime_ns, 大小) memo，`_is_raw` 走它 | SOXL put 2020-10..2026-09 加载 1.69 s | 0.50 s | 同上 |
| 4 | `iq.day_frame`：`Day` 按天 `scan_parquet().filter(date)`，去掉 `lru_cache` 两个整月 | SPY 42 个交易日逐日建 `Day`：2.18 s，峰值增量 1.71 GB | 2.05 s，0.57 GB | SPY 42 天 + IWM 20 天的合约键、bid / ask 矩阵、链与 Δ 逐位相同 |
| 5 | `spread.Chains`：整表按 (date, expiration, strike) 排一次、整列转 numpy、每条链是切片视图；`exps` 按 q 中首次出现的顺序建 | SOXL put 36 万行、5,661 条链 1.13 s | 0.03 s | `by` 各列数组、`exps` 内容与顺序逐位相同；q 不被改动（`features` 的 iv_atm 平局取决于 q 的行序） |
| 6a | `opt.bt.Book`：`_side`（当天某到期某方向的链）、`chain`、`by_delta` 的有效链与 Δ、`series`（逐腿全部日期盘口）按键 memo，上限 4096、满了清空；`Book.row` 用行权价 → 行号 memo 取当天某条腿，`g01_paths.one` 不再每条腿过滤整天的表；`panel.book_dates` 只读两列取开仓日，不为取日期多建一个 `Book` | IWM 长面板 68 个开仓日 3,064 条路径 5.0 s；主进程多占约 0.6 GB | 0.9 s；不占 | 路径逐位相同；15 个标的 `book_dates` 与 `Book.dates` 全同 |
| 6b | `opt.chain.implied_vol`：√T、ln(F/K)、F − K 提到二分循环外，超过 2^18 个元素分块交给线程 | `enrich` IWM dte50 11.0 s、SPY dte50 23.9 s（峰值 4.7 GB） | 2.4 s、7.6 s（峰值不变） | `enrich` 输出逐位相同；`iq.Day` 的链与 Δ 逐位相同 |
| 6c | `gex`：`chains` 用 `scan_parquet` 先过滤再选列，`oi` 用 `load_cached(lazy=True)` 过滤后按立即读取的顺序排；`gamma` 直接写 scipy 1.18 `_norm_pdf` 的公式，σ√T、0.5·s·s 每天算一次 | SPY build 21.9 s、IWM 14.2 s；两次读 2.0 s；峰值 3.52 GB | 8.1 s、4.5 s；0.4 s；3.25 GB | `gex_SPY` / `gex_IWM` 逐位相同 |

几处与盘点时的估计不同：

- 第 2 条盘点时写的"单日扫描 0.25 s → 0.017 s"在 polars 1.44.2 上不能复现：旧表达式本身已经很快（0.015 s），改后 0.008 s。SOXL 加载变快主要靠第 3 条的 memo（单开 memo：1.69 s → 0.50 s）。
- `enrich` 盘点时以为要做 polars 惰性化，剖析后 94% 的时间在 `implied_vol` 的 60 步二分（IWM 10.3 s / 11 s），polars 部分合计不到 0.5 s，所以改的是数值部分。SPY 峰值 4.7 GB 来自几份整表大小的 polars 帧，这次没动。
- `gex` 的大头是 `norm.pdf` 每次调用的参数检查（14 万次调用占 build 六成），不是读取。
- 第一遍剖析用的是 cProfile；用户随后要求统一用 pyinstrument。用 pyinstrument 复查时又找出两块：`g01_paths.one` 每条腿过滤整天的表、`by_delta` 每次重做 `bid > 0` 与 Δ 过滤（面板路径 1.9 s → 0.9 s），以及 `gex` 每次重算 σ√T（9.6 s → 8.1 s）。`enrich` 剩下的时间全在二分线程里，没有可省的 Python 开销。

顺带修了 `test_child_processes_fill_both_slots` 的偶发失败：多个进程在 Windows 上追加同一个 trace 文件不是原子的，丢一个 `end` 峰值就多算 1（main 上单跑 20 次挂 12 次）；改成每个进程写自己的带时刻 trace、测试里按时刻合并后，20 次全过。

### 列式面板的约定

- `panel_io.write` 要求每条路径的字段顺序等于 `FIELDS`，否则报错（字段变了要同步 `SCHEMA`）。`final` 原来是 int 或 float，存成 Float64 + `final_int` 标记，读回时还原类型；列 `i` 是原 pickle 的行号，格子内开仓日的顺序和格子的顺序都按它还原。
- 读出的数组是一个格子共享缓冲区上的切片视图；消费方只读（2026-10-09 grep 过没有原地写）。
- `out/panel_<SYM>.pkl`（免费档）仍入库，就地转出的 `panel_*.parquet` 不入库（`out/.gitignore`、`long/.gitignore`）；`panel.py` 重建时只写 parquet，parquet 比 pickle 新就不再转。

## Alternatives considered

- **只加进程、不改算法**：改动最小。否掉：SPY 每进程 4 GB，开 3 个进程就超过空闲内存；而且 `Day` 那个 O(天数 × 行数) 的扫描，进程越多浪费越多。
- **整月 `sink_parquet` 一步写盘**：最新 Polars 推荐的流式写法，实测最快（1.9 s）。否掉作为默认：峰值来自解码整月原始列（3.3 GB），写盘方式改变不了这一点；分块读才能把峰值压下来。块大小做成参数，内存够时可以设成 31 天。
- **逐日读**：峰值最低（1.3 GB）。否掉作为默认：逐日读 7.7 s，比 7 天一块慢一倍。第 2 条改完后单日扫描只快了约一倍（见上），仍不值得换。
- **IV 改用 Newton 迭代**（`IB2/scripts` 框架里已由[回测性能第二阶段](2026-10-15-backtest-callback-perf-relax-bit-exact.md)改用：核对口径换成 bitcheck 逐表相同；本条仍适用于旧链 `opt.chain`）：几步就收敛，比 60 步二分快得多。否掉：数值结果会变，所有依赖 IV / Δ 选腿的面板和榜单都得重跑、重新核对；分块多线程已经把 SPY 从 23.9 s 降到 7.6 s，且逐位不变。
- **盘中路径 pickle 按分钟分片**（盘点第 6 条之一）：原意是全维度构建（36 个分钟点）时只读要用的分钟。不做：L 只建 2 个分钟点，现存最大的 `i1330_IWM.pkl` 读入 0.39 s / +158 MB，其余 ≤ 21 MB；全维度的 `paths_entry` / `paths_grid` 已不在盘上，没有可核对的收益。以后重建全维度面板再按 `panel_io` 的做法改。
- **`gex` 把 81 个价位并成一个 (81, 合约数) 矩阵一次算**：省掉 81 次小数组调用的开销，逐位相同。否掉：SPY 每天几千个合约，矩阵临时数组出了缓存，build 反而从 9.6 s 变成 16.3 s（pyinstrument：`gamma` 11 s）。改成只把不随价位变的 σ√T、0.5·s·s 提出来。
- **剖析器用 cProfile**：标准库自带，第一遍就是用它找到 `implied_vol` 和 `norm.pdf` 的。否掉作为统一做法：逐函数插桩的开销会放大小函数，输出是平铺的函数表，看不出热点挂在哪条调用路径下；pyinstrument 采样、直接给调用树，用户指定统一用它。
- **面板仍用 pickle、只把进程数降下来**：不改格式。否掉：每个进程仍要 1.2–2.0 s 解开整份面板、常驻约 2 GB，可每档只用 330 格里的十几格。

## Consequences

- **收益**：L 的整条重建从"本机内存不够、要几十分钟"变成约 3 分钟；L 榜（`s15_lbasis`）本身 8 s → 2 s、峰值 2.18 GB → 0.48 GB；`unified` 14 进程从约 29 GB 降到约 5 GB，本机可以放心并行。新写的代码有了明确的写法和核对要求，审查时可以对照规则表逐条检查。
- **代价**：`load_cached(lazy=True)` 返回不排序的结果，调用方必须自己排；`ISIG_MINS` / `S9_ENTRIES` 建出的面板是不完整的，只能给 L 用，S7 / S9 的完整研究仍要用全量。面板多了一份 parquet（第一次读时转，几秒）；`Book` 的 memo 让返回的 DataFrame / 行 dict 变成共享对象，调用方不能原地改。`Chains.by` 的数组是大数组的视图，pickle 时各自拷贝。
- **还没做**：`enrich` 的 SPY 峰值 4.7 GB（几份整表帧）；盘中路径 pickle 的分片（见上）。`thetadl` 的 `option-quote` 按时间窗过滤（如只取 15:50）仍要解码全天行，SPY 一季度 7–10 s / 2.5 GB，行组按天划分，统计跳不过。
