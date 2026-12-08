# IB2 高负载代码规范

适用于 IB2 里所有读大数据、建缓存 / 面板、跑回测（含 `scripts/` 的框架、`scripts/plugin/` 与 `strategy/` 的策略）的代码，新写的和改动的都按这里做。
推进流程、口径和其它代码规范在 [AGENTS.md](AGENTS.md)。理由与早期实测见
[高负载代码规范笔记](../.agents/notes/implemented/process/2026-10-09-high-performance-code-rules.md)；`scripts/` 的历轮实测在本文三；下载与读 hive 在本文四。

## 一、通用规则

| 触发 | 必须这样做 | 不要这样做 |
|---|---|---|
| 动手优化之前、改完之后 | 统一用 pyinstrument 剖析（`Profiler()` 包住要测的调用，或 `pyinstrument 脚本.py`；要按函数汇总时用 `-r json` 输出再算 self / inclusive 时间），从调用树里最大的几块下手；改完再剖一遍，确认热点挪了地方 | 凭直觉猜瓶颈；混用 cProfile 等其它剖析器 |
| 写或优化 polars 代码之前 | 查当前版本（`python -c "import polars; print(polars.__version__)"`）和最新文档 docs.pola.rs，先找有没有现成的惰性 / 流式接口（`scan_*`、`sink_parquet`、`collect(engine="streaming")`、`collect_batches`、`partition_by`、`rle_id`、`replace_strict` 等），用 `LazyFrame.explain()` 看过滤有没有下推 | 凭记忆写旧 API；手写 Python 循环去做 polars 一个表达式能做的事 |
| 读 Parquet / ThetaData 原始数据后要过滤、选列 | `pl.scan_parquet` 或 `thetadl.load_cached(..., lazy=True)`，先接 `filter` / `select` 再 `collect`；过滤只引用这张表自己的列，外部映射（收盘价等）用 `replace_strict` 变成列，保证条件能下推到读文件；排序放在过滤之后 | `read_parquet` / 先 `collect` 整月再过滤；先 `join` 再按 join 进来的列过滤（挡住下推）；在过滤之前排序（排序挡住下推，整段数据先排一遍） |
| 一次要处理的数据可能上 GB（如 SPY 1 分钟报价一个月） | 按时间分块读（块大小做成参数，docstring 写实测的时间 / 峰值内存），块内 `collect(engine="streaming")`；块按时间先后拼接，块内排序即全局有序 | 整月一次读进来再全局排序 |
| polars 2.0 的 `collect()`（默认流式引擎） | 查询是几十个 `scan` 的 `concat`（每个文件各自过滤）时显式 `collect(engine="in-memory")`；文件同构、过滤相同就合成一个 `pl.scan_parquet(文件列表)`，两个引擎都快；单个大扫描 + `group_by` 用流式（按行组并行）。改了引擎要实测两种，结果逐值核对 | 不看查询形状就用默认引擎（几十个分支的 `concat` 在流式里慢 6–10 倍，见本文三 第四轮） |
| 组内按某列取最后 / 最前一行（as-of 快照） | `pl.col(...).max_by("minute")` / `min_by`（走流式快速路径）；多个时刻一次算完：按"第一个 ≥ 它的时刻"分桶、一次 `group_by`、`int_ranges` + `explode` 铺开（`engine.market.asof_snapshot_lazy`） | 每个时刻各 `filter → sort → group_by().last()` 一遍；`get(arg_max())`、`sort_by().last()`（流式里退回整表物化，峰值 5 GB） |
| 很多个小的惰性查询（如逐日查询） | 能并成一个扫描就并（日期界写进原始时间列、保住下推）；并不了的每几个合成一次 `collect`，合并的个数做成参数，写明实测 | 逐个 `collect`（单线程排队） |
| 循环里按日期 / 键取子集 | 先 `partition_by(..., as_dict=True)` 或 dict 建索引，循环里 O(1) 取；已排序的按二分切片（`df.slice`，零拷贝） | 每次循环对整表 `filter`（O(次数 × 行数)） |
| 按组逐个 Python 循环填数组 | 一次算分组边界，向量化写进二维数组（`arr[gid, col] = ...`），前向填充等也按矩阵做 | 每组 `np.full` + 逐组赋值 |
| 同一派生结构被反复查询（行权价列表、到期列表、某天某到期的链、逐腿盘口） | 构建时预计算一次（如 `engine.market._Chains.arrays`：整列一次转好 numpy、按链取视图），或按键 memo（设上限，如 `engine.market.Market.quotes`），返回值只读 | 每次调用重新扫描全部键 / 重新过滤整天的表；上限很小的 memo 被多遍回测反复冲掉 |
| 要把 polars 列转成 numpy 反复用 | 表先是单块（`collect().rechunk()`），没有空值的数值列 `to_numpy` 就是零拷贝；只有两三种取值的字符串列用 `Enum`（UInt8） | 多块表整列 `to_numpy`（每列一份拷贝）；String 列存方向、类别（每行约 16 B） |
| 缓存 / 快照里用了 `group_by`、`unique`、`partition_by(maintain_order=False)` | 落盘前按键排序（或 `maintain_order=True`）；格式变了在文件名里升版本号，旧缓存自动作废 | 不排序就落盘：行序随哈希变，下游按行序取并列值时，同一份数据建两次缓存回测结果不同 |
| 逐元素数值迭代作用在上百万元素（IV 二分、Black-76） | 不随迭代变的量提到循环外；超过约 2^18 个元素分块交给 `ThreadPoolExecutor`（numpy / scipy ufunc 放开 GIL）；热循环里直接写公式（`norm.pdf` → `np.exp(-x**2/2.0)/√(2π)`）；换收敛更快的算法（如 IV 二分 → Newton）可以，但要在真实调用上报与旧算法的最大差，并用 `bitcheck --only <代表档>` 确认回测表逐表相同 | 不量差异就换算法；热循环里调 `scipy.stats` 分布对象；不量就把小数组循环并成大矩阵（会出缓存变慢） |
| 逐元素迭代被调几千次、每次只有几个元素（如 SOXL 每天反解 1 个 ATM 价） | 先录下真实调用的元素数分布；少于分界（实测 15–20 个元素）的走 Python float 标量循环，同一迭代式；在真实框架负载（新进程里 `load_market` + `gate.evaluate`）上量端到端 | 只看重放基准就上 numba（每进程导入 + 加载缓存内核约 0.35 s，单次 evaluate 里净慢） |
| 只有两三个元素的数组运算被调几十万次 | 写成标量循环，累加顺序与原来一致（numpy 对少于 8 个元素的求和是 0.0 起逐个加），用随机输入逐位核对 | 两条腿也走 numpy（固定开销比计算大）；把 Python `sum` 换成 numpy 求和（3.12 起 `sum` 对浮点数是补偿求和，最后几位不同） |
| 面板 / 缓存是 dict 套 dict 的大 pickle，消费方只用其中几格 | 存列式 Parquet（一行一条记录，数组用 List 列，按键排序、带原行号列保序），按键惰性读，读过的留在进程里（`ab_xasset/panel_io.py`） | 每个进程 `pickle.loads` 整份 |
| 研究面板只用到一部分维度（分钟、开仓时点、流） | 用环境变量 / 参数只建要用的部分（如 `ISIG_MINS`、`S9_ENTRIES`），默认仍是全量 | 为一个结论重建全部维度 |
| 多进程 | 先改算法再加进程；进程数 × 每进程常驻内存（含 `lru_cache` 的大帧，`maxsize` ≤ 2）不超过空闲内存（本机约 6 GB）；用 spawn | 盲目加进程；`lru_cache(maxsize=None)` 缓存月度大帧 |
| 任何性能改写 | 逐位核对改前改后输出（`DataFrame.equals`、`np.array_equal(..., equal_nan=True)`），并报告改前改后耗时与峰值内存（`psutil` RSS）；核对脚本放 `sellput/explore/` 或 `IB2/temp/` 内，用完删除 | 只看"跑得通"；不核对就替换缓存 |

## 二、回测框架与策略插件（`scripts/`）

`on_time` 每天回调几次，全段要调几千次，每次多花 0.1 ms，累计就是秒级；evaluate 还要把新方案和对照各跑 FULL / OOS / $1M 几遍，
bitcheck 一次几十个变体 × 3 遍。所以回调里的每一步都要便宜。各轮实测的数字见本文三。

### 1. 怎么量、怎么比

- 峰值内存用一个后台线程每 20 ms 读 `psutil.Process().memory_info().rss` 取最大值；分阶段看时在加载后、每遍回测后各打一次 RSS。
- 和旧代码比耗时：在 `IB2/temp/` 建旧 commit 的 worktree，`IB2/data` 用目录联接指回原始数据，复制 `scripts/_cache/minute/`，两边用同一份缓存、依次（不并行）跑。
- 逐位核对：`python -m scripts bitcheck --base <改前的引用> --only <代表档…>`（[scripts/README](scripts/README.md)）。不要再手写核对脚本。
  默认只跑代表档（AGENTS 七.1）；全量（不加 `--only`）要先向用户说明理由、经同意再跑。
  它对每张表只算摘要（schema + 行数 + `hash_rows`），按"代码内容 + data 指纹 + 版本"缓存，所以改前那棵树通常直接命中；
  变体按文件排序后切成几个连续块多进程跑。2026-10-12 实测（74 个变体 × 3 遍）：

  | 情形 | 耗时 |
  |---|---|
  | 两棵树都没缓存，4 个进程 | 约 2 × 62 s |
  | base 命中缓存，只跑改后的树 | 62 s |
  | 两边都命中（代码与数据都没变） | 1–2 s |
  | 只看几个变体（`--only VS15 VS1`） | 约 10 s |

### 2. 框架已经做了的（写策略时直接用）

- `Market` 每个标的只存一张链表 + 键 → (起点, 行数)，`eod_chain` / `minute_chain` 是零拷贝切片（不 `partition_by` 成上万个小帧，见三 第一轮）。
- 链表加载时 `rechunk` 成单块，`right` 是 `Enum(["C", "P"])`；整列 numpy 只转一次，`view.chain_arrays(sym, minute, cols)` 给当前这条链的视图：
  到期是距 1970-01-01 的天数（用 `market.day_number(E)` 比），`right` 给"是否 call"，可加 `Need.extra` 声明的列（如 `volume`）。
- `view.quotes` 用整列视图，先比行权价一列，再在命中的几行里核对到期与方向。
- `view.history(t, upto=)` 按日期二分切片；只要收盘价时用 `view.closes(t, upto=)`（numpy 视图，不经 polars）。要最后几行先 `.tail(n)` 再 `to_list`。
- `view.cached(key, fn)`：只依赖行情的派生量，按 (时刻, 键) 跨回测复用。FULL、OOS、$1M、新方案和对照共用同一个 `Market`，选腿、远期、IV 只在第一遍算。
- `Result.until(end)`：IS 与 FULL 同起点同本金，evaluate 直接从 FULL 截出 IS，不再单独跑。
- `fill.executable_net` 一维报价走标量循环。
- 分钟快照一个 (标的, 时刻, 月) 一个文件，文件内按 (date, expiration, strike, right) 排序，文件名带版本号（`SNAP_VERSION`）和原始文件内容指纹的哈希；
  时刻组合有重叠的策略共用文件，缺的时刻每月一次扫描、单遍 as-of、流式引擎建齐（实测见 docstring），`load_market` 把各标的缺的月汇总到一个进程池里建；读时一个 `scan_parquet` 读全部文件。
- 派生缓存（分钟快照、EOD 链、配腿 `.npy`）按原始文件的内容指纹（`thetadl.fingerprint`：parquet 的大小 + footer）判断失效，不看修改时间：从 HF 下载、同步、touch 后不重建。
- `plugin/weekday.py`：链级的 IV / Δ / 远期（`put_greeks`）按 (标的, 到期) 缓存，各流只在上面挑腿（`pick_strikes`）；尾部预算 `tail_qty` 同一时刻按 (持仓, 情景) memo。

### 3. 写策略时

1. **先剖析再改。** 用 pyinstrument 包住 `backtest(...)`（或 `Profiler()` 包住 `scripts.__main__.main(["run", ...])`），从调用树里最大的几块下手；改完再剖一遍。
2. **只依赖行情的量交给 `view.cached`。** 选腿、远期、IV / Δ、已实现波动、利率、尾部情景参考价，都只取决于此刻的行情和流的参数，不取决于权益和持仓。
   用 `bt.view.cached(("模块名.量名", 参数…), lambda: ...)` 包起来，同一时刻的几条流、几遍回测就共用一份。fn 里不能读账户、权益、持仓或策略的可变状态；张数、尾部预算这些依赖账户的，每次照算。
   键里要写全影响结果的参数，**也只写真正影响结果的参数**：只依赖链的量（IV、Δ、远期）按 (标的, 到期) 缓存，依赖流参数的挑选（Δ、宽度）在上面做。
3. **日线按日期截，不要再 filter。** 用 `bt.view.history(t, upto=d)` 拿 `date ≤ d` 的日线；要 `date < t` 就传 `upto=t - timedelta(days=1)`；要某天以前最后一个收盘价，取 `history(t, upto=d)["close"][-1]`。不要在返回的帧上再 `.filter(pl.col("date") ...)`。
4. **链上的计算用 numpy。** 回调里用 `bt.view.chain_arrays(...)` 拿视图，按到期 `exp == day_number(E)` 取掩码，之后的筛选、排序、透视都在 numpy 上做（参考 `scripts/plugin/weekday.py` 的 `_greeks`、`strategy/soxl.py` 的 `_pick`）。
   不要在几百行的小表上反复 `filter` / `sort` / `pivot` / `iter_rows`，每次 polars 调用都有约 0.1 ms 的固定开销。视图是共享的，不要原地改。
5. **查报价走框架。** 用 `bt.view.quotes(contracts, minute)`，不要自己给整条链建 dict。整段固定的东西（交易日历）每次回测取一次，不要每天 `view.calendar()` 再 `index`。
6. **热循环里少碰对象属性。** 每个情景、每个持仓都要算的东西（如腿的到期价值），先把腿拆成元组（`lru_cache`），同一时刻不变的中间量 memo 起来。
7. **不要依赖偶然的行序。** 分钟链按 (到期, 行权价, 方向) 排好序；EOD 链保持原始文件的行序。策略里有"并列取第一个"的地方，要先想清楚取的是哪一个，并写成确定的规则。
8. **改写要逐位核对。** 见上面"怎么量、怎么比"。改了数值计算的函数，另在真实链上逐个比较新旧函数的输出（链上的平价远期 `forward_from_cols` 在 IS 段 6.6 万个链 × 到期上比过）。

## 三、实测记录（#62）

### 第一轮：框架与 VS15（2026-10-10，记录 10）

| 操作（VS15） | 改前 | 改后 |
|---|---|---|
| `python -m scripts run VS15`（FULL，含加载） | 14.7 s / 峰值 2.53 GB | 4.5 s / 1.43 GB |
| evaluate 对 VS1（gate.evaluate） | 加载 2.3 s + 74.6 s / 2.56 GB | 0.9 s + 5.2 s / 1.48 GB |
| 单跑 IS 段回测 | 12.0 s | 2.8 s |
| 全段分钟快照重建（135 个月） | 交接时估计约 40 分钟 | 192 s / 3.4 GB |

改法：链表 + 键索引代替 1.3 万个小帧；`history` 二分；`quotes` 按链 memo；`view.cached`；`Result.until`；分钟快照排序落盘（修掉了行序随哈希变、回测不可复现的问题）。

### 第二轮：23 档全部迁入后（2026-10-10，记录 12）

剖析对象是全部 23 档 evaluate。改前在 e242440 的 worktree 上量，同一份缓存上 69 份结果与改前逐位相同。

| 操作 | 改前（e242440） | 改后 |
|---|---|---|
| 全部 23 档 evaluate（含加载） | 30.6 s / 峰值 1.55 GB | 15.5 s / 1.64 GB |
| `python -m scripts run VS15` | 4.1 s / 1.47 GB | 2.3 s / 1.61 GB |
| `python -m scripts run SOXLCW1` | 2.8 s / 0.30 GB | 1.6 s / 0.33 GB |
| 23 档 × 3 遍回测 | 27.9 s | 9.1 s |

pyinstrument 下 evaluate 全套 50.7 s → 26.7 s，痛点与改法：

| 痛点（改前占比） | 原因 | 改法 |
|---|---|---|
| `Market.quotes` + `_chain_arrays`（约 11 s） | 链的 numpy 列按链现转、memo 只留 32 条，evaluate 每遍回测都重转；每查一腿在整条链上比三列再求与 | `_Chains` 整列转一次 numpy、各链取视图；先比行权价一列，再在命中的几行里核对到期与方向 |
| `tail_qty` / `combo_payoff`（约 6 s） | 每个情景、每个旧仓逐腿取对象属性算到期价值；同一时刻开几单时账本整张重算 | 腿拆成 (比例, 行权价, 方向, 乘数) 元组；同一时刻按 (持仓, 情景) memo 旧仓的值和冲击后的价格表；求和仍用 Python `sum` |
| 选腿的 IV 二分（约 3.7 s） | 同一时刻同一到期，Δ / 宽度不同的几条流各算一遍整条链的 IV | `put_greeks` 按 (标的, 到期) 缓存，各流只 `pick_strikes` |
| `_pick` 里 polars 的 filter / iter_rows（约 2.4 s） | 每次在几百行的小表上 filter 再逐行建 dict | 用 `view.chain_arrays` 的视图（weekday 与 soxl） |
| `executable_net`（约 2 s） | 两条腿也走 numpy 小数组 | 一维报价走标量循环（30 万组随机报价核对逐位相同） |
| `gate_ok` 的 FOMC（约 0.8 s） | 每次扫 64 个日期 | 排好序二分 |

内存：
- 整列 numpy 要求表是单块，多块时 `to_numpy` 整列拷贝（全段约多 0.5 GB）。
- 加载时 `collect().rechunk()`，`right` 列从 String 转成 `Enum`（UInt8），全段省约 0.24 GB，抵掉大部分 rechunk 的代价；峰值仍比改前多约 0.1 GB，是 rechunk 后分配器留着的内存。
- 试过但不划算的：
  - 另存一列 int64 合约键，一次比较查报价（快一点，多 135 MB）；
  - 不 rechunk、让 numpy 自己拷（峰值 1.84 GB）；
  - 先拷成 numpy 再零拷贝建回 DataFrame（与 rechunk 同样峰值：加载的峰值主要是解码 zstd-19 文件留下的）。

剩下的热点很分散：`tail_qty` 的逐项求和（约 4 s，要再快就得换 numpy 求和、数值不再逐位相同）、`max_loss`（约 1.8 s，按 (腿, 净价) memo 的哈希开销与计算相当）、Python 回调本身。

### 第三轮：限价单的分钟路径（2026-10-12，#41 记录 70）

限价单逐分钟看真实报价（`Market.minute_path`）：VS15M5 一遍 FULL 回测约 100 s → 1.9 s。当时的做法（按天缓存原始分钟报价、按腿读缓存）已被第七轮的"直接对原始月文件按腿读、配腿结果落盘"取代，数字见第五、七轮。

### 第四轮：升级 polars 2.0（2026-10-15）

polars 2.0 的 `collect()` 默认用流式引擎。不改代码时，回测结果逐值不变，但加载变慢 2–3 倍：几十个月文件的 `concat` 在流式引擎里慢 6–10 倍。来由、核对与被否方案见[polars 2.0 升级笔记](../.agents/notes/implemented/process/2026-10-15-polars-2-engine-by-query-shape.md)。

| 操作 | 1.44.2 旧代码 | 2.0 旧代码 | 2.0 新代码 |
|---|---|---|---|
| `python -m scripts run IWMWG60` | 1.9 s / 0.69 GB | 3.3–4.0 s / 0.56 GB | 1.7–1.8 s / 0.76 GB |
| `python -m scripts run VS15` | 3.0 s / 1.60 GB | 8.1–9.1 s / 1.27 GB | 2.8–2.9 s / 1.84 GB |
| 分钟快照建一个月（SPY 2026-04，4 个时刻） | 4.89 s / 2.63 GB | 7.5–8.0 s | 1.49 s / 1.71 GB |
| 快照月文件读入（SPY 全段） | 0.06 s | 0.21 s | 0.04 s |

改法（都在 `scripts/engine/market.py`）：
- EOD 链 `collect(engine="in-memory")`；
- 快照月文件一个 `scan_parquet(文件列表)` 读入；
- 快照构建改成整月一次 `load_cached`、单遍 `asof_snapshot_lazy`（`max_by` + `int_ranges` 铺开），用 `collect(engine="streaming")`；
- `bitcheck` 的 `hash_rows` 只给 `seed`。

剖析 evaluate 时 polars 已不是主要矛盾：回测回调占一半以上（`weekday._open` → `put_greeks` → `implied_vol`）。

### 第五轮：回调热点（#107，2026-10-16）

剖了两个不同插件的策略（`run IWMWG60` 走 weekday、`run SOXLCW1` 走 soxl）找公共瓶颈，放开"必须逐位相同"——有数值变化就逐条说明量级并跑 `bitcheck` 确认不改选腿与成交（AGENTS 七.1）。详见 #107 记录 11–12。

| 操作 | 改前（r1 收尾） | 改后 |
|---|---|---|
| `evaluate VS15 对 VS1` | 1.53 s | 1.20 s |
| `evaluate SOXLCW1 对 SOXLF` | 1.49 s | 0.79 s |
| `run SOXLCW1` backtest | 1.35 s | 0.53 s |
| `run IWMWG60` backtest（热） | 0.68 s | 0.21 s |

1. **`implied_vol` 二分 60 步 → Newton**（`scripts/plugin/greeks.py`）。公共最大热点；SOXL 每天只反解 1 个 ATM 价也要跑满 60 步。从 Manaster–Koehler 拐点起步、对虚值一侧反解，一般 4–8 步到机器精度，30 步没收敛的退回二分。与二分差 ≤ 3e-11（3115 次真实调用），不改选腿。**试过但不采用**：Halley（三次收敛）与 Newton 等速——迭代数被最慢的深虚值元素经 `all()` 栅栏卡住，每步成本在 2 次 `ndtr`；剔除工作集破栅栏，但 ~100 元素上 gather 开销反超（慢 2×）。显式闭式精度不够（选腿要 IV 准）。
2. **`minute_path` 配腿结果落盘**（`_day_leg_rows`，`scripts/_cache/legs/`）。进程内 memo 跨进程不命中：IWMWG60 一遍 162 单落在 162 天，每单都要打开当天缓存、解析一百多个行组元数据配腿。配腿结果（四个 numpy 数组）按 (腿, 天, 文件组, 原始文件指纹) 存一个 .npy，命中只读几 KB（约 0.1 ms），run / evaluate / bitcheck 共用。原始文件一变指纹就变。
   - 瓶颈量清楚再改：162 次查询里 polars scan 0.27 s、pyarrow 只读元数据 0.08 s、读整天 0.59 s——**慢在每单的文件打开 + 元数据解析，不是解码量**，所以落盘整条配腿结果而非换读法。

3. **`implied_vol` 单元素走标量 Python**（`_iv_one`，#107 记录 14）。在真实回测调用上量（3115 次：1459 次单元素、其余 ≥ 17 个元素）：numpy 路径每次调用的 ufunc 调度约 50–90 µs，与元素数几乎无关；同一 Newton 迭代用 Python float 逐步算约 4 µs。标量约 5 µs/元素，分界在 15–20 个元素，所以只给单元素开路径。与 numpy 路径差 ≤ 1e-14（真实调用）/ 2e-12（随机输入、σ√T < 7）。evaluate SOXLCW1 里 IV 0.195 → 0.115 s；VS15 等 weekday 档不受影响。
   - **试过但不采用**：
     - numba 逐元素内核：重放快 6.6×（0.28 → 0.042 s），但每个进程要付导入约 0.2 s + 首次加载缓存内核约 0.15 s，单次 evaluate 里净慢（IWMWG60 IV 0.04 → 0.17 s）；
     - Jäckel《Let's Be Rational》的四阶 Householder：高阶导都是 vega 的倍数、不多算 N，numpy 里迭代 7 → 4.6 步但每步 ufunc 多约 60%，打平；标量里 3.3 vs 4.4 µs，但在 σ√T > 7 的病态区与 numpy 路径 NaN 判定不同，不值得分叉；
     - Jäckel 的低价区目标 1/ln b：要配套有理初值，从拐点起步会冲出定义域；
     - numpy 迭代到只剩 ≤ m 个未收敛元素时交给标量收尾（破栅栏只 gather 一次）：与只做单元素路径相比无可测收益。

没再往下挖的：`forward_from_cols` 全程仅 0.084 s（3189 次、26 µs 每次）；`cached` 自身开销极小（profile 里是含 `fn()` 的 inclusive）。单次 `run` 的固定开销（scipy / polars 导入 ~0.36 s）已反超回测，但那在 evaluate / bitcheck 的重负载里摊薄。

### 第六轮：hive 新数据路径下的冷读（#114，2026-10-22）

新数据路径或改了原始文件后，第一次回测要从原始 zstd-19 文件建分钟快照与每天的 `minute_path` 缓存（冷启动），热缓存下回测本来就只要 0.6–1.2 s。
下面是全新空缓存时 `python -m scripts run <变体>`（FULL）的耗时，括号里是热缓存：

| 变体 | 改前 | 改后 |
|---|---|---|
| IWMWG60 | 101 s（0.61 s） | 25.9 s（0.58 s） |
| VS15 | 88 s（1.20 s） | 22.6 s（1.19 s） |
| QQQW | 139 s（1.13 s） | 44.5 s（1.03 s） |
| SOXLF | 0.8 s（0.63 s） | 0.8 s（0.60 s） |

1. **读原始列的两个逐行表达式**（`thetadl._exp` / `_ny`）。IWM 1 分钟报价一年 8000 万行：只解码要的列 0.31 s，但研究视图要 3.5 s（49 s CPU）。
   - `expiration.str.to_date()` 不给格式，每块先推断，0.89 s；写明 `%Y-%m-%d` 0.13 s（查遍 47,648 个原始文件的行组 min / max 都是这个格式）；
   - 带时区列的 `.dt.date()`、`.dt.time()` 各自逐行换算时区；先 `replace_time_zone(None)` 换成美东墙钟，同一个 select 里只算一次；
   - dte、单边、时间窗条件改为接在视图后面、用视图的列（`_scope`），不再在原始列上重算一遍交易日与到期日。
   - 结果：一年快照查询 9.7 s → 1.3 s；`load_cached` / `load_range(raw=True)` 9 类端点 × 3 种读法与改前逐值相同，快 2–15 倍。
2. **分钟快照每个子进程建 12 个月**（`SNAP_MONTHS_PER_PROC` 1 → 12）。一个月降到约 0.1 s 后，每个子进程约 0.35 s 的启动反成大头：
   IWM 24 个月 10.9 s → 3.0 s（子进程峰值 2.2 GB），SPY 24 个月 7.3 s / 3.6 GB。
3. **hive 分区剪枝**（`hive.dirs(…, a, b)`）：`thetadl._sources` 与 EOD 指纹只列与窗口相交的 year / month 分区；读一天只列 1 个目录，不再列全段八十多个。`_parse_name` 按文件名 memo；`_quote_params` 按 (根, 标的, 时刻) memo。

核对：`bitcheck --only IWMWG60 VS15 SOXLF QQQW` 36 张表相同；4 档 FULL 在全新冷缓存上与改前逐表相同。

试过但不采用：
- 多开快照子进程：IWM 4 个 × 6 个月 2.8 s，但合计峰值 7.9 GB（流式引擎本身已用满多核）；
- 多个月并成一个流式查询：与逐月同速（CPU 已打满）；
- 冷路径跳过每天的 `minute_path` 缓存、直接对原始月文件按腿读：0.10–0.26 s 对 0.16–0.36 s，差在噪声里，还失去同天换腿的复用；
- 每天的缓存改 lz4：写快约 40%，但缓存大 50%（3.9 → 约 5.8 GB）；
- 按目录 mtime memo 目录列表：NTFS 改名、删除文件时不更新目录 mtime，会读到旧列表。

本轮之后剩下的冷路径大头是每天第一次建 `minute_path` 缓存和旧路径目录的逐文件检查；第七轮已处理。

### 第七轮：冷读三个痛点、按内容判断失效（#114 续，2026-10-22）

冷启动（全新缓存；或 HF 同步后原始文件的修改时间全变、缓存按 mtime 判断全部作废）下，QQQW 一次 `load_market` + FULL 回测
（`sellput/explore/coldread/profile_cold.py QQQW <空缓存目录> --noprof`，本机 NVMe、16 核）：

| | 冷：load_market | 冷：backtest | 冷：合计 | 热：合计 |
|---|---|---|---|---|
| 改前 62c5d0b | 46.5 s | 25.3 s | 71.8 s | 0.75 s |
| 1–2 项（5b67b3e） | 49.7 s | 4.2 s | 53.9 s | — |
| 1–4 项 | 36.2 s | 4.1 s | 40.3 s | 0.87 s |

热缓存另用 `warm_pair.py`（已删，见 git 6ea097b）与改前（3410ba9）交替成对量 4 轮，两边相同（合计 1.52–1.59 s 对 1.52–1.60 s；与上表测法不同，含策略导入）。

改前剖析（pyinstrument，本进程、冷启动）：分钟快照 42.5 s（IWM / SPY / QQQ 各 70 个月）、`minute_path` 每天建缓存 26.4 s（265 天，其中 `sink_parquet` 21.2 s）、`thetadl._sources` 6.5 s。

1. **`minute_path` 不建按天缓存**，直接对原始月文件按腿读（`_raw_day`）。QQQ 一天 87.5 万行：建缓存（排序 + 4096 行一组写 zstd）76 ms，而 QQQW 只用 15:50–16:00（全天的 2.8%）；
   腿的 `strike.is_in` 和日期界都下推到 parquet 扫描（`explain()` 里有 SELECTION），研究视图只算命中的几百行：一单 87.5 → 8.1 ms，逐值相同。QQQW 冷回测的配腿 25.3 → 4.2 s。
2. **研究视图的美东墙钟改整数换算**（当时的 `thetadl._ny(span=…)`）：每段 (lo, hi) 内至多一两次夏令时切换，写成 when 链加偏移，1990–2040 每一分钟与逐行换时区相同。快照一月 SPY 0.33 → 0.25 s。
   2026-12-01 原始文件全部是原生格式（date 整数 + ms_of_day）后已删：日期、钟点直接由整数得到，不经时区。
   **`_sources` 用 `os.scandir` 的名字字符串**，命中的才建 Path：每次 4.6 → 1.3 ms。
3. **分钟快照一个 (标的, 时刻, 月) 一个文件**（`SNAP_VERSION` 3，`_snapshot_plan`）。as-of 快照里各时刻的结果互不相干，按单个时刻存后，时刻组合有重叠的策略共用文件、缺的时刻一遍建齐。
   早先按整组时刻存，IWM 7 组、SPY 4 组时刻各把同一份原始月文件整月扫一遍：SPY 4 组共约 60 s，现在一遍 17.8 s；5 个标的全部 350 个月 54.7 s。
   `load_market` 先汇总各标的缺的月，一个进程池建完（子进程启动每次 0.25–0.35 s：SPY / QQQ / IWM 全段在子进程里建比本进程慢 1.5–2 s，两轮成对量一致），
   每个子进程建 36 个月（SPY 70 个月 12 / 35 / 70 个月每进程 17.8 / 16.8 / 16.5 s，子进程峰值 3.0–3.5 / 3.5–3.8 / 3.6–4.3 GB）。
   `_Chains` 按 (日, 时刻) 切片，文件按 (月, 时刻) 排、文件内按 (日, 合约) 排即可，不用全局排序；每条链内的行序同改前。
4. **按内容判断失效**（`thetadl.fingerprint`）：parquet 取"大小 + footer"的 blake2b（footer 里有每个行组每列的压缩字节数、行数、min / max），
   其它文件哈希全文，按 (路径, mtime_ns, 大小) 在进程内 memo，每个文件约 40 µs，不需要落盘的索引。EOD 链、配腿 `.npy` 的键和快照文件名里，
   原来的 (名字, mtime, 大小) 换成 (名字, 指纹)。键里不放路径，缓存拷到别的机器、数据挪进 hive 分区（同名硬链接）都照样命中。
   - 指纹列的是文件超集（EOD：该标的名字带 eod 的全部文件；快照：该标的该月全部 1 分钟报价文件），不按 load_cached 实际读哪几个剪：
     先试过用 `_sources` 挑出实际读的段，但挑来源要读每个文件的 schema（`_is_raw`，约 0.6 ms 一个），热跑 QQQW 0.75 → 1.2 s，不采用；
   - `bitcheck.data_fingerprint`：parquet 记 (路径, 大小)、其它文件哈希全文，0.96 s（全读 4.8 万个 footer 冷 16 s、热 4.7 s，不采用）。

核对：
- v3 快照与已有的 v2 逐月逐时刻比（含行序）、再比整表每条链：IWM / SPY / QQQ / SOXX 全部相同；
  SOXL 用改前的代码重建 v2，与 v3 的 140 个时刻 × 月文件全部相同（核对脚本 `check_snap.py`、`old_snap.py` 已删，见 git 6ea097b）。
- QQQW 从全新空缓存冷跑，三张表与改前（62c5d0b）相同；`bitcheck --base 3410ba9 --only IWMWG60 VS15 SOXLF QQQW VS15M5 VS15XE`：54 张表相同。

试过但不采用：
- 全段夏令时切换表上 `search_sorted` + `gather`（流式里慢 8 倍）、按年 `gather` / `replace_strict`；
- `_sources` 按日期剔掉 end < job.a 的来源：来源全被剔掉时 `load_cached` 会抛 FileNotFoundError（原来返回空表），改变语义；
- 快照在原始列上分组后再转研究列（只快 15%，要复制一份视图逻辑）、right 先转 Enum 再分组（不变快）、5 列键打包成 Int64（打包比省下的贵）；
- 利用原始文件 (日, 合约, 分钟) 的行序免哈希分组：依赖行序，太脆；
- 快照全在本进程建：RSS 涨到 4.7 GB 不还；
- 分钟快照、EOD 缓存传 HF：按内容判断失效后，同步原始数据不再作废派生缓存，暂不需要。

剩下的冷路径：分钟快照每月是 CPU 瓶颈（SPY 一月墙钟 0.26 s、CPU 3.3 s：解码原始列约 0.6、视图约 1.7、as-of 约 1.6 CPU·s），单月再提速空间不大；
QQQW 也建 IWM / SPY 的快照（尾部情景要两边该分钟的远期），属于策略语义。

### 第八轮：只认原生格式后的视图（DOWNLOAD.md 二 C3，2026-12-01）

原始文件全部转成 thetadatadx 原生格式后，`thetadl` 删掉官方格式分支、时区换算（`_ny` / `_clock`）、价格尾差还原（`_cents`）与"没有价格"→ NaN（`_quote_price`）。
视图只剩整数运算与改名：`date` = 整数 date 列，`minute` = ms_of_day × 10⁶ 转 Time，strike / bid / ask 是原始列。
`temp/c3/bench.py`（每项 3 次取最小，本机 16 核，热文件缓存）：

| 读法 | 改前 | 改后 |
|---|---|---|
| QQQ 一天两条腿（`strike.is_in` + `expiration ==`，minute_path 的读法） | 25.1 ms | 6.9 ms |
| QQQ 一天整链 87.5 万行 | 25.4 ms | 19.2 ms |
| QQQ 一月两个时刻的 as-of 快照 | 346 ms | 281 ms |
| SPXW 一年 EOD（dte ≤ 45）259 万行 | 83.7 ms | 70.3 ms |
| QQQ 一年 OI 116 万行 | 16.0 ms | 14.8 ms |

腿的读法提速最多：原来视图里的 strike 是 `_cents(strike)` 算出来的列，`strike.is_in` 推不到读文件，整天 87.5 万行先过视图再筛；现在 strike 是原始列，按行组 min / max 跳过。
结果与改前逐值比（`temp/c3/compare.py`）：行数、键列、其它列相同；价格差 ≤ 1 ULP（SPXW 行权价 9e-13）；"没有价格"的行 NaN → 0（QQQ 一天 2,238 行），快照里 0 行（被 ask > 0 滤掉）。
`market.py` 三个缓存版本各加 1 后，`bitcheck --base f3b3635 --only IWMWG60 VS15 SOXLF QQQW`：36 张表非浮点列全同，浮点最大相对差 1.8e-15。

## 四、ThetaData 下载（`download/`）

理由与实测见[换成 thetadatadx](../.agents/notes/implemented/process/2026-11-30-thetadata-client-thetadatadx.md)（取代[自写 numba 解码](../.agents/notes/implemented/process/2026-10-11-thetadata-fast-decode-network-first.md)）。

| 触发 | 必须这样做 | 不要这样做 |
|---|---|---|
| 下载慢 | 先查网络：只收不解码量一次吞吐（本机经 mihomo，2026-10-11 为 0.02–1.3 MB/s），看日志里 `reconnect` 有多少；再用 pyinstrument 分清等网络（gRPC `__next__` / `lock.acquire`）和本地 CPU | 先改代码、加进程、加 `--workers` |
| 建 ThetaData client 下载数据 | 只经 `thetadl.make_client()`，一个进程一个 client，全部线程共用；它返回 `tdxclient.Client`（thetadatadx-py，Rust 解码，原生格式原样返回）。新环境先 `pip install thetadatadx-py` | 直接用官方 `ThetaClient(...)` 下大批数据（SDK 逐值解码约 4 万行/秒，且与 thetadatadx 不能同时登录）；为盘中端点开子进程（每个子进程一条冷 TLS 连接，见下一行） |
| 盘中逐日端点的并行 | 单进程线程池（`Downloader._days`，槽数 × `OVERSUB` 个线程按天领取），共用一条 HTTP/2 连接，在途由 `request_slot` 信号量封顶。2026-10-31 实测 QQQ 1m dte2 四天 147 万行，成对交替两轮：旧版 spawn 4 个子进程 18.8 / 16.5 s，线程池 10.5 / 10.0 s，SDK 请求累计 33 → 20 s，输出按键排序后相等 | 子进程池 + `SharedSession`；跨进程文件锁当请求槽（轮询 50 ms）；`--rpm` 节流（官方只限并发） |
| 改 `tdxclient.py`，或升级 `thetadatadx-py` | 跑 `test/test_tdxclient.py`（缺列会直接报错）。2026-11-30 基线：QQQ / IWM / SPXW / VIX 1 分钟、AAPL / RUTW EOD、SPY / QQQ OI 八个整月与 `data/extra` 逐值相同 | — |
| 价格的空值与尾差 | 原生值原样用：价格是最近的双精度，"没有价格"是 0（报价两侧同时为 0）；用价格前按**有效报价 = ask > 0** 过滤（快照 `asof_snapshot_lazy` 已是这样），规则见 `thetadl`「原始格式」 | 还原官方 SDK 的浮点尾差；把 0 改成 NaN（polars 里 `NaN > 0` 为真，挡不住） |
| `Stream removed (End of TCP stream)` | 链路断开，`_kind` 为 `dropped`，1 s 后重发（`DROP_RETRIES` 次）；断得频繁就换代理节点或给 `thetadata.us` 单独配路由 | 给断流加长退避；把它当成会话失效重新登录 |
| 执行者（网络线程、盘中逐日线程）个数 | 槽数 × `thetadl.OVERSUB`（2）：请求返回就放槽，拼接、写分片在槽外做，由另一个执行者顶上槽。2026-10-16 实测 RUTW 1m dte45 五天 84.5s → 68.3s、三天 50.3s → 35.3s，输出逐值相同；EOD / 持仓量卡在服务端出数据（SPY 一个月收流 0.3–0.5 MB/s，同一代理拉 HF 约 20 MB/s），没有变化 | 执行者只开槽数那么多 |
| 想更快 | 按研究需要收紧 `--max-dte`、`--right`、`--window`；先下宽的超集，窄的由本地推导；在途请求数 = 订阅档上限（Standard 4，第 5 个起服务端回 `RESOURCE_EXHAUSTED`）。1 秒 / tick 报价逐行权价、`right='both'` 一天一请求（2026-11-30：1 秒 11–12 万行/秒，tick 约 100 万行/秒） | 加 `--strike-range`（实测更慢）；1 秒 / tick 用行权价通配或 `strike_range`（服务端慢 10–100 倍、常断流）；预投超过账户并发的请求；多开 gRPC 通道（+5–10%，在噪声内）；指望 flat file（要 Pro） |
| 怀疑请求切块、gRPC 窗口或收流 CPU 拖慢 | 2026-10-16 小量实测已排除：EOD 首包 0.3–0.8 s，耗时与字节数成正比（BAC 一个月 2.8 MB 8.6 s、一季 9.5 MB 29.3 s）；收流 4.1 s 只用 1.2 s CPU；`grpc.http2.lookahead_bytes` 放大到 64 MB 不变快；股票 EOD 两个槽占用 99%。下载/解码再拆、背压改按字节，估计只省 1m 批尾约 2–5% | 把 EOD 改成按季或按年请求；为提速重写下载流水线 |
| 比较快慢 | 同一天成对交替、每次新连接、至少 2 对；墙钟波动大时比进程 CPU 时间；核对两边内容按键排序后相等（服务端每次请求的原始行序不同） | 单次墙钟定结论；要求两次请求的原始行序相同 |

### 富途 1 分钟 K 线（`download/futudata.py`）

| 触发 | 必须这样做 | 不要这样做 |
|---|---|---|
| 下载慢 | 耗时几乎全在等服务器（QQQ 一个月 2 万行约 7 s，本地 CPU 0.16 s），服务端吞吐随并发线性涨：按自然季度一次请求（`max_count=None` 一次取完）、40 线程、共用一个 `OpenQuoteContext`。2026-10-22 QQQ / SOXL / IWM 243 个标的月 7.0 → 0.209 s / 个，60 档 × 81 个月 20 分钟 | 逐月请求（卡在每 30 s 60 次的频率上限，0.50 s / 个）；4–6 个月一次（内存 3–4 GB，不更快）；每线程一个连接 |
| 改请求区间 | 起点固定在季度第一天：服务器按请求起点决定半天市盘后补位的根数，对齐后与逐月请求逐值相同 | 起点随缺的月份变 |
| 频率 | 每 30 s ≤ 55 次（`RATE`，上限 60 留余量）；"频率太高"等 30 s 重试，额度不足 / 不支持直接停 | 贴着 60 次跑（本地计时与服务端有偏差，会被拒） |

### 读 hive 数据（`download/hive.py`）

| 触发 | 必须这样做 | 不要这样做 |
|---|---|---|
| 读某个标的的一段数据 | `hive.scan(数据集, 标的, a, b)`：先按目录名剪出相交的分区（单日只列 1 个目录），再 `scan_parquet(文件列表, hive_partitioning=True)`。2026-10-23 IWM 实测（`sellput/explore/hive_paths/bench_scan.py`）：单日 1 分钟报价 13.5 ms、EOD 全段 69 ms | 整数据集 glob 再按 `underlying` 过滤（polars 每次先列全部文件，单日 214 ms、EOD 199 ms） |
| 要按文件名挑规格、算内容指纹（thetadl._sources、market 的缓存键） | `hive.dirs` / `hive.files` 列剪枝后的目录 / 文件，只看文件名字符串 | 为挑文件把整个分区读进来 |
