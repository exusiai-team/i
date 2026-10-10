# IB2 高负载代码规范

适用于 IB2 里所有读大数据、建缓存 / 面板、跑回测（含 `scripts/` 的策略插件）的代码，新写的和改动的都按这里做。
推进流程、口径和其它代码规范在 [AGENTS.md](AGENTS.md)。理由与实测见
[高负载代码规范笔记](../.agents/notes/implemented/process/2026-10-09-high-performance-code-rules.md)。

## 一、通用规则

| 触发 | 必须这样做 | 不要这样做 |
|---|---|---|
| 动手优化之前、改完之后 | 统一用 pyinstrument 剖析（`Profiler()` 包住要测的调用，或 `pyinstrument 脚本.py`），从调用树里最大的几块下手；改完再剖一遍，确认热点挪了地方 | 凭直觉猜瓶颈；混用 cProfile 等其它剖析器 |
| 写或优化 polars 代码之前 | 查当前版本（`python -c "import polars; print(polars.__version__)"`）和最新文档 docs.pola.rs，先找有没有现成的惰性 / 流式接口（`scan_*`、`sink_parquet`、`collect(engine="streaming")`、`collect_batches`、`partition_by`、`rle_id`、`replace_strict` 等），用 `LazyFrame.explain()` 看过滤有没有下推 | 凭记忆写旧 API；手写 Python 循环去做 polars 一个表达式能做的事 |
| 读 Parquet / ThetaData 原始数据后要过滤、选列 | `pl.scan_parquet` 或 `thetadl.load_cached(..., lazy=True)`，先接 `filter` / `select` 再 `collect`；过滤只引用这张表自己的列，外部映射（收盘价等）用 `replace_strict` 变成列，保证条件能下推到读文件；排序放在过滤之后 | `read_parquet` / 先 `collect` 整月再过滤；先 `join` 再按 join 进来的列过滤（挡住下推）；在过滤之前排序（排序挡住下推，整段数据先排一遍） |
| 一次要处理的数据可能上 GB（如 SPY 1 分钟报价一个月） | 按时间分块读（块大小做成参数，docstring 写实测的时间 / 峰值内存），块内 `collect(engine="streaming")`；块按时间先后拼接，块内排序即全局有序 | 整月一次读进来再全局排序 |
| 很多个小的惰性查询（如逐日建快照） | 每几个合成一次 `collect`，让 polars 并行跑；合并的个数做成参数，写明实测（`engine.market.SNAP_CHUNK_DAYS`） | 逐个 `collect`（单线程排队） |
| 循环里按日期 / 键取子集 | 先 `partition_by(..., as_dict=True)` 或 dict 建索引，循环里 O(1) 取；已排序的按二分切片（`df.slice`，零拷贝） | 每次循环对整表 `filter`（O(次数 × 行数)） |
| 按组逐个 Python 循环填数组 | 一次算分组边界，向量化写进二维数组（`arr[gid, col] = ...`），前向填充等也按矩阵做 | 每组 `np.full` + 逐组赋值 |
| 同一派生结构被反复查询（行权价列表、到期列表、某天某到期的链、逐腿盘口） | 构建时预计算一次，或按键 memo（设上限，如 `opt.bt.Book._cached`、`engine.market._Chains.arrays`（整列一次转好、按链取视图）），返回值只读 | 每次调用重新扫描全部键 / 重新过滤整天的表 |
| 缓存 / 快照里用了 `group_by`、`unique`、`partition_by(maintain_order=False)` | 落盘前按键排序（或 `maintain_order=True`）；格式变了在文件名里升版本号，旧缓存自动作废 | 不排序就落盘：行序随哈希变，下游按行序取并列值时，同一份数据建两次缓存回测结果不同 |
| 逐元素数值迭代作用在上百万元素（IV 二分、Black-76） | 不随迭代变的量提到循环外；超过约 2^18 个元素分块交给 `ThreadPoolExecutor`（numpy / scipy ufunc 放开 GIL）；热循环里直接写公式（`norm.pdf` → `np.exp(-x**2/2.0)/√(2π)`）；逐位核对 | 换收敛更快但数值不同的算法（下游面板、榜单全得重跑）；热循环里调 `scipy.stats` 分布对象；不量就把小数组循环并成大矩阵（会出缓存变慢） |
| 面板 / 缓存是 dict 套 dict 的大 pickle，消费方只用其中几格 | 存列式 Parquet（一行一条记录，数组用 List 列，按键排序、带原行号列保序），按键惰性读，读过的留在进程里（`ab_xasset/panel_io.py`） | 每个进程 `pickle.loads` 整份 |
| 研究面板只用到一部分维度（分钟、开仓时点、流） | 用环境变量 / 参数只建要用的部分（如 `ISIG_MINS`、`S9_ENTRIES`），默认仍是全量 | 为一个结论重建全部维度 |
| 多进程 | 先改算法再加进程；进程数 × 每进程常驻内存（含 `lru_cache` 的大帧，`maxsize` ≤ 2）不超过空闲内存（本机约 6 GB）；用 spawn | 盲目加进程；`lru_cache(maxsize=None)` 缓存月度大帧 |
| 任何性能改写 | 逐位核对改前改后输出（`DataFrame.equals`、`np.array_equal(..., equal_nan=True)`），并报告改前改后耗时与峰值内存（`psutil` RSS）；核对脚本放 `sellput/explore/` 或 `IB2/temp/` 内，用完删除 | 只看"跑得通"；不核对就替换缓存 |

## 二、回测框架与策略插件（`scripts/`）

`on_time` 每天回调几次，全段要调几千次，每次多花 0.1 ms，累计就是秒级；evaluate 还要把新方案和对照各跑 FULL / OOS / $1M 几遍。
2026-10-10 按下面几条改完框架和 VS15 策略（现 `strategy/vs15.py`）后，在同一份缓存上实测，结果逐位不变（#62）：

| 操作（VS15） | 改前 | 改后 |
|---|---|---|
| `python -m scripts run VS15`（FULL，含加载） | 14.7 s / 峰值 2.53 GB | 4.5 s / 1.43 GB |
| evaluate 对 VS1（gate.evaluate） | 加载 2.3 s + 74.6 s / 2.56 GB | 0.9 s + 5.2 s / 1.48 GB |
| 单跑 IS 段回测 | 12.0 s | 2.8 s |
| 全段分钟快照重建（135 个月） | 交接时估计约 40 分钟 | 192 s / 3.4 GB |

2026-10-10 第二轮（#62 记录 12）：23 档全部迁进框架后，对 evaluate 全套（23 档、21 组 `gate.evaluate`）重新用 pyinstrument 剖析再改。
同一份缓存上 23 档 × (FULL, OOS, $1M) 共 69 份结果的 equity / trades / events 与改前逐位相同。改前的数字在 e242440 的 worktree 上量：

| 操作 | 改前（e242440） | 改后 |
|---|---|---|
| evaluate 全套（23 档 21 组，含加载） | 30.6 s / 峰值 1.55 GB | 15.5 s / 1.64 GB |
| `python -m scripts run VS15`（FULL，含加载） | 4.1 s / 1.47 GB | 2.3 s / 1.61 GB |
| `python -m scripts run SOXLCW1` | 2.8 s / 0.30 GB | 1.6 s / 0.33 GB |
| 23 档 × 3 遍回测（共用一个 Market） | 27.9 s | 9.1 s |

剖析（pyinstrument 下 evaluate 全套 50.7 s → 26.7 s）看到的痛点与改法：

| 痛点（改前占比） | 原因 | 改法 |
|---|---|---|
| `Market.quotes` + `_chain_arrays`（约 11 s） | 链的 numpy 列按链现转、memo 只留 32 条，evaluate 每遍回测都重转；每查一腿在整条链上比三列再求与 | `_Chains` 整列转一次 numpy、各链取视图（`chain_arrays`）；先比行权价一列、再在命中的几行里核对到期与方向 |
| `tail_qty` / `combo_payoff`（约 6 s） | 每个情景、每个旧仓逐腿取对象属性算到期价值；同一时刻开几单时账本整张重算 | 腿预先拆成 (比例, 行权价, 方向, 乘数) 元组（`lru_cache`）；同一时刻按 (持仓, 情景) memo 旧仓的值和冲击后的价格表。求和仍用 Python `sum`（3.12 起是补偿求和，换 numpy 会差最后几位） |
| 选腿的 IV 二分（约 3.7 s） | 同一时刻同一到期，Δ / 宽度不同的几条流各算一遍整条链的 IV | 链级的量（put 排序、IV、Δ、远期）拆成 `put_greeks`，按 (标的, 到期) 缓存；各流只在上面挑腿（`pick_strikes`） |
| `_pick` 里 polars 的 filter / iter_rows（约 2.4 s） | 每次在几百行的小表上 filter 再逐行建 dict | 直接用 `view.chain_arrays` 的 numpy 视图 |
| `executable_net`（约 2 s） | 两条腿也走 numpy 小数组，固定开销比计算大 | 一维报价走标量循环（累加顺序同 numpy 少于 8 个元素的求和，30 万组随机报价核对逐位相同） |
| `gate_ok` 的 FOMC（约 0.8 s） | 每次扫 64 个日期 | 排好序二分 |

内存：整列 numpy 要求表是单块，多块时 `to_numpy` 整列拷贝（全段约多 0.5 GB）。加载时 `collect().rechunk()`，并把 `right` 列从 String（每行约 16 B）
转成 `Enum(["C", "P"])`（UInt8），全段省约 0.24 GB，抵掉大部分 rechunk 的代价。试过不划算的：另存一列 int64 合约键做一次比较（快一点，多 135 MB）、
不 rechunk 让 numpy 自己拷（峰值 1.84 GB）、先拷成 numpy 再零拷贝建回 DataFrame（与 rechunk 同样峰值：加载的峰值主要是解码 zstd-19 文件留下的）。

框架已经做了的（写策略时直接用）：
- `Market` 每个标的只存一张链表 + 键 → (起点, 行数)，`eod_chain` / `minute_chain` 是零拷贝切片。早先 `partition_by` 成 1.3 万个小帧，多占 1.1 GB。
- `view.chain_arrays(sym, minute)`：当前这条链的 numpy 视图（到期给距 1970-01-01 的天数，用 `day_number(E)` 比；`right` 给"是否 call"；可加 `cols=(…, "volume")`）。
  链表是单块、`right` 是 Enum，整列只转一次 numpy。
- `view.history(t, upto=)` 按日期二分切片；`view.quotes` 用整列 numpy 视图，先比行权价再核对到期与方向。
- `view.cached(key, fn)`：只依赖行情的派生量，按 (时刻, 键) 跨回测复用。FULL、OOS、$1M、新方案和对照共用同一个 `Market`，选腿、远期、IV 只在第一遍算。
- `Result.until(end)`：IS 与 FULL 同起点同本金，evaluate 直接从 FULL 截出 IS，不再单独跑。
- 分钟快照按 (date, minute, expiration, strike, right) 排序落盘，文件名带版本号（`SNAP_VERSION`）；每 5 天的逐天查询并成一次 collect（`SNAP_CHUNK_DAYS`，实测见 docstring）。

写策略时：
1. **先剖析再改。** 用 pyinstrument 包住 `backtest(...)`（或 `Profiler()` 包住 `scripts.__main__.main(["run", ...])`），从调用树里最大的几块下手；改完再剖一遍。
2. **只依赖行情的量交给 `view.cached`。** 选腿、远期、IV / Δ、已实现波动、利率、尾部情景参考价，都只取决于此刻的行情和流的参数，不取决于权益和持仓。用 `bt.view.cached(("模块名.量名", 参数…), lambda: ...)` 包起来，同一时刻的几条流、几遍回测就共用一份。fn 里不能读账户、权益、持仓或策略的可变状态；张数、尾部预算这些依赖账户的，每次照算。键里要写全影响结果的参数（标的、到期、Δ、宽度等）。
3. **日线按日期截，不要再 filter。** 用 `bt.view.history(t, upto=d)` 拿 `date ≤ d` 的日线；要 `date < t` 就传 `upto=t - timedelta(days=1)`；要某天以前最后一个收盘价，取 `history(t, upto=d)["close"][-1]`。不要在返回的帧上再 `.filter(pl.col("date") ...)`，那样每次都扫整张表。
4. **链上的计算用 numpy。** 回调里用 `bt.view.chain_arrays(...)` 拿视图，按到期 `exp == day_number(E)` 取掩码，之后的筛选、排序、透视都在 numpy 上做（参考 `scripts/plugin/weekday.py` 的 `_greeks`、`strategy/soxl.py` 的 `_pick`）。不要在几百行的小表上反复 `filter` / `sort` / `pivot` / `iter_rows`，每次 polars 调用都有约 0.1 ms 的固定开销。
   **缓存键按"真正依赖什么"拆开**：只依赖链的量（IV、Δ、远期）按 (标的, 到期) 缓存，依赖流参数的挑选（Δ、宽度）在上面做，几条流共用一份。
5. **查报价走框架。** 用 `bt.view.quotes(contracts, minute)`，不要自己 `iter_rows()` 给整条链建 dict。整段固定的东西（交易日历）每次回测取一次，不要每天 `view.calendar()` 再 `index`。
6. **不要依赖偶然的行序。** 分钟链按 (到期, 行权价, 方向) 排好序；EOD 链保持原始文件的行序。策略里有"并列取第一个"的地方，要先想清楚取的是哪一个。
7. **改写要逐位核对。** 先存改前的 `Result`，改完对 `equity` / `trades` / `events` 三张表做 `DataFrame.equals`；evaluate 比较 `Verdict.numbers`。改了数值计算的函数，另在真实链上逐个比较新旧函数的输出（链上的平价远期 `chain_forward` 在 IS 段 6.6 万个链 × 到期上比过）。要和旧代码比速度，在 `IB2/temp/` 建旧 commit 的 worktree，用同一份缓存跑。
