# Agent Note: 回测性能第二阶段——以 bitcheck 逐表相同代替逐值相同、IV 改 Newton 加单元素标量路径、配腿结果落盘

Status: implemented

## Problem

[polars 2.0 升级](2026-10-15-polars-2-engine-by-query-shape.md)之后，回测与评估的耗时已不在 polars，而在回调和加载：`evaluate VS15 对 VS1` 4.81 s、`run IWMWG60` 1.8 s，其中开仓选腿（`weekday._open`）约占一半，链上 IV 反解是两个插件（weekday、soxl）的公共热点，SOXL 每天只反解 1 个 ATM 价也要跑满 60 步二分。

[高负载代码规范](2026-10-09-high-performance-code-rules.md)当时否掉了"IV 改用 Newton"，理由是数值会变、下游面板和榜单都得重跑。在纯 numpy 下保持逐位相同，IV 已经没有再快的余地（#107 记录 2）：剩下的耗时几乎全是每个 ufunc 约 1 µs 的调度，60 步 × 十几个 ufunc。不改这条约束，公共热点就动不了。

## Decision

### 核对口径：逐值相同 → bitcheck 回测表逐表相同

逐位相同只是回归检查，证明优化没有顺带改行为，并不证明原结果正确；AGENTS 七.1 要求的是"有变化要能逐条说明原因"。现在数值函数允许换算法，条件是两条都满足：

- 在真实回测调用上（录下 IWMWG60 + SOXLCW1 + VS15 的全部 `implied_vol` 输入：3115 次调用、14.1 万元素）报新旧最大相对差和 NaN 位置；
- `python -m scripts bitcheck --base <改前>` 全部变体 × (FULL, OOS, $1M) 的 equity / trades / events 逐表相同，也就是不改任何选腿与成交。

规则写在 `IB2/PERFORMANCE.md` 一节"逐元素数值迭代"一行。

### `implied_vol`（`IB2/scripts/plugin/greeks.py`）

- **numpy 路径**：Newton 迭代总波动 s = σ√T，从 Manaster–Koehler 拐点 s* = √(2|ln F/K|) 起步（价格对 s 左凸右凹，从拐点出发单调收敛），平值时用 Brenner–Subrahmanyam 近似起步；恒对**虚值一侧**反解时间价值，30 步不收敛的元素退回 60 步二分。与旧二分最大差 2.8e-11。
- **单元素路径** `_iv_one`：同一 Newton 迭代（起点、夹边界、收敛判据、二分后备）用 Python float 逐步算，N 用 `math.erfc`，与 numpy 路径差 ≤ 1e-14（真实调用），σ√T < 7 的随机输入差 ≤ 2e-12。
- 分界只开在 1 个元素：真实调用只有两类，单元素（1459 次，SOXL 每天的 ATM 价）和 ≥ 17 个元素（整条链）；标量约 5 µs/元素，与 numpy 的分界在 15–20 个元素。

### 配腿结果落盘（`IB2/scripts/engine/market.py` `_day_leg_rows`）

`minute_path` 的配腿结果（分钟、腿序号、bid、ask 四个数组）按 (腿, 天, 文件组, 原始文件指纹) 存成一个 .npy，放 `scripts/_cache/legs/`。run / evaluate / bitcheck 查的是同一批单，进程内 memo 跨进程不命中，落盘后命中只读几 KB。原始文件一变，指纹就变，缓存自动作废。当时的瓶颈在每单打开按天的原始分钟缓存、解析一百多个行组的元数据，不在解码量：162 次查询里 polars scan 0.27 s、pyarrow 只读元数据 0.08 s、读整天 0.59 s。按天的缓存后来已删，没命中时 `_raw_day` 直接对原始月文件按腿读（一单约 8 ms），配腿结果的落盘保留，见 [PERFORMANCE.md](../../../../IB2/PERFORMANCE.md) 第七轮。

### 第一轮的 10 项（都逐位相同）

按 polars 2.0 升级时剖出的清单逐项做（#107 记录 1–10）：

- 远期：已排序链用相邻比较代替 `np.unique`，`np.median` 手写；
- 加载：`_sources` 目录扫描按进程 memo，EOD 链按需落已过滤缓存（加载 1.01 → 0.19 s）；
- `scipy.stats` 延迟到 `dsr` 里导入（CLI 导入 0.55 → 0.18 s）；
- `minute_path` 在进程内按 (腿, 天, 文件组) memo 当天整段（`_day_paths`）；
- `quotes` 按 (合约, 天, 时刻) memo；
- RV 门槛只转最后 n+1 行，`view.closes` 给 numpy 收盘价视图；
- 分钟快照建多个月时交给 spawn 子进程，每个子进程建 `SNAP_MONTHS_PER_PROC` 个月就退出，峰值不随月数涨。

## Alternatives considered

- **numba 逐元素内核**（Jäckel 风格，每个元素各自收敛、破掉 `all()` 栅栏）：在重放基准上快 6.6×（0.28 → 0.042 s），是所有方案里最快的。否掉：每个进程要付导入约 0.2 s + 首次加载缓存内核约 0.15 s，在真实 evaluate 里净慢（IWMWG60 的 IV 0.04 → 0.17 s）。第一轮也否过一次：热导入 0.23 s、冷导入 1.6 s，scipy 1.18 的 `cython_special` 不再导出 `ndtr`。
- **四阶 Householder / Halley**（Jäckel《Let's Be Rational》，2015；高阶导都是 vega 的倍数，不多算 N）：numpy 里迭代 7 → 4.6 步，但每步 ufunc 多约 60%，打平。标量里 3.3 vs 4.4 µs，但在 σ√T > 7、价格贴近上限的病态区，与 numpy 路径的 NaN 判定不同；为 1 µs 让两条路径语义分叉不值得。
- **Halley + 收敛即剔除工作集**：本想破掉"整批等最慢元素"的栅栏。否掉：每步要 gather 9 个数组，在 ~100 元素上开销反超，慢 2×。
- **低价区目标 1/ln b**（Let's Be Rational）：深虚值收敛快。否掉：要配套有理初值，从拐点起步会冲出定义域；整套 LBR 实现与维护成本高。
- **显式闭式**（Corrado–Miller、Stefanica–Radoičić、Schadner 2026）：无迭代。否掉：精度约 1–2%，IV 反推 Δ 选腿，差 1% 会选错行权价。
- **固定步数不判收敛**：想省掉每步的归约。否掉：固定 6 步还有 7837 个元素要退回二分，整体比 Newton 慢。
- **numpy 迭代到只剩 ≤ m 个未收敛时交给标量收尾**：只 gather 一次。否掉：与只做单元素路径相比，没有可测收益。
- **加载时整段链一次向量化算 IV / 同一时刻几条链并批**：否掉：前者多算几个数量级用不到的元素；后者实测 1064 个时刻里 766 个只有 1 条链。
- **`tail_qty` 换 numpy 求和**：否掉：Python `sum` 是补偿求和，换了最后几位不同，而它直接决定张数。

## Consequences

- **收益**（单案例，同一份缓存）：
  - `evaluate VS15 对 VS1` 1.53 → 1.20 s，`evaluate SOXLCW1 对 SOXLF` 1.49 → 0.79 s（第二轮收尾）；
  - `run SOXLCW1` backtest 1.35 → 0.53 s，`run IWMWG60` backtest 热跑 0.68 → 0.21 s；
  - 全量 bitcheck（120 × 3，热缓存）约 92 → 15 s；
  - 单元素路径让 SOXLCW1 evaluate 里的 IV 0.196 → 0.117 s。
- **代价**：
  - IV 数值与旧二分差到 1e-11 量级，以后比较新旧结果只能看 bitcheck 的表，不能逐值比 IV；
  - `implied_vol` 有两条实现，改迭代式时两边都要改，`test_scalar_path_matches_vector` 守住一致性；
  - `scripts/_cache/legs/` 多一类落盘缓存（IWMWG60 一遍 162 个 .npy，4.5 MB）。
- **已知上限与重访信号**：
  - 单次 `run` 的固定开销（scipy / polars 导入约 0.36 s）已超过回测本身；
  - IV 剩下的是整条链调用上的 numpy 调度，再快只能换编译内核。如果出现常驻进程（一次导入、跑大量回测），numba 内核的固定成本就摊得开，应重测；
  - bitcheck 出现表不同时，必须逐条说明是哪个数值变化改了哪一笔选腿。

## Verification

- `python -m scripts bitcheck --base 5ddb656`（第二轮对第一轮收尾）与 `--base 38443e5`（单元素路径）各 1080 张表逐表相同；
- 在 `IB2/` 下 `python -m unittest discover -s scripts/tests -t .`，209 个通过，含 `test_greeks.test_scalar_path_matches_vector` 与 `test_leg_rows_on_disk`；
- 过程与数字见 issue #107 记录 1–14，实测表在 `IB2/PERFORMANCE.md` 三、第五轮。
