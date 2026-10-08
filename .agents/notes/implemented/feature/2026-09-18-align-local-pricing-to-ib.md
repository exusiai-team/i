# Agent Note: 本地定价对齐 IB 的 carry，回测只回放快照

Status: implemented

## Problem

默认 `engine="auto"` 下 `Quote.price` 来自 IB、希腊字母来自本地 BS，两者口径不同。RTX
20261016 200C（σ=0.24、spot 194.12）实测：IB 模型价 3.06292，本地同 IV 只有 2.91422，
差 **−4.85%**。这个价格是要拿去挂单的，而用它给 IB 的价对冲时 delta 也差 1.2 个点。

「对齐」卡在客户端控制不了 IB 的口径：`calculateOptionPrice(contract, volatility,
underPrice, optPrcOptions)` 没有任何 r/q 参数（`ib_async 2.1.0`，`ib.py:1726`），回复里的
`pvDividend` 实测是 `None`。所以只能**反解**——把 IB 的模型价当目标，问「什么样的 `r − q`
能让本地 BS 复现它」。

回测那头的要求是「离线数据与 IB 一致」，但 IB 不提供历史期权链：`reqHistoricalData` 只能
按 conId 取**单个**合约，过期合约更拿不到 conId。链只能在自己取数的那一刻录下来。

## Decision

**1. 反解 IB 的等效 carry，而不是猜 r/q。**

- `implied_carry(ib_price, spot, strike, T, sigma, r, right, lo=-0.20, hi=0.30, tol=1e-10)`
  —— 二分反解 `x = r − q`，使 `bs_price(..., q=r-x, right)` 复现 IB 的价。收缩方向按
  `right` 判（call 随 x 递增、put 递减）。两端同号、或区间退化（两端价格相同，例如深虚/深实让
  `NormalDist().cdf` 两端都下溢成 0）都返回 `nan`；nan 的语义与 `implied_vol` 一致：
  **这个 IB 价在给定模型下没有对应 carry**，不是「接近端点」。
- `ib_carry(ib, symbol, expiry, volatility, ...)` —— 对最多 `max_strikes` 个行权价取 IB 的
  模型价、逐行反解，给出统计与复现残差（可识别性判定与只在 reliable 行上统计，见
  [carry 的可识别性、美式提前行权与快照口径](../bug-fix/2026-09-18-carry-identifiability-and-american-premium.md)）。
  **它不需要期权盘口**，收盘后、甚至盘前都能跑（实测盘前 07:00 ET 仍可用）。单行失败不中断，
  全失败抛 RuntimeError 并带逐行原因。`wait` 透传给 `read_spot`。
- carry 的另一条来源是 put-call parity（`carry_source="parity"`，opt-in），见
  [put-call parity 口径的 forward / carry 估计](2026-09-18-parity-implied-forward.md)；
  IB 价里的美式提前行权价值见 [美式定价进模块](2026-09-18-american-pricing-and-early-exercise.md)。

**2. `align="ib"`：价格与希腊字母同口径。**

`price_option(..., align="ib")` 用反解出的 carry 重算本地价与希腊字母，于是
`price_local == IB 的价`（实测 `engine_gap` 从 −0.392 收到 −2.7e-10），对齐前的差留在
`provenance["engine_gap_before_align"]`，并写出 `carry_ib / q_aligned / q_own / ib_model_price /
ib_pv_dividend / ib_assumptions`。delta/theta 用 `q_aligned = r − carry_ib` 重算：只有调用方的
r 就是 IB 内部 r、且无离散股息时才等于 IB 的 greeks，否则差 O((r_IB − r)·T)；要对照看
provenance 的 `ib_greeks`。默认 `align="own"`，价格、希腊字母、provenance 与不对齐时逐键逐值
相同。拿不到 IB 模型价时 `align="ib"` **抛 RuntimeError**，不静默降级；`align` 只接受
`own` / `ib`。

**3. 回测只回放快照，回放重建该到期日自己的微笑。**

`record_chain_snapshot(ib, symbol, expiries, path, ...)` 把取数那一刻的 spot、链上盘口与
IV、IB 模型价、`carry_ib` 一起落 Parquet（23 列、zstd、临时文件 + `os.replace`，
`schema_version` 写进每一行）；非有限值（nan/±inf）一律写 null，0 / 0.0 仍是真实值。

`replay_from_snapshot(path, expiry, strike, right="C", *, symbol=None, exclude_target=True)`
只用这份文件在**纯本地**路径上回放：

- 读侧先校验列集合与 `schema_version`（必须等于 `_SNAPSHOT_SCHEMA_VERSION`，否则
  RuntimeError 并报出文件里的版本）。
- `carry_ib` 取该到期日非 null 值的**中位数**，`q = r − carry_ib`，
  `F = spot·e^{carry_ib·T}`（与 `ideal_price` 的前向价同一口径）。
- 目标行以外各行的 `(strike, iv_mid)` → `fit_smile(points, F, degree=_REPLAY_SMILE_DEGREE)`
  （`_REPLAY_SMILE_DEGREE = 2`）；`anchors = [(T, smile.atm_iv)]`，`smile` 传给
  `ideal_price(..., term_mode="flat_vol", smile=smile)`，于是 `iv = iv_atm + smile.shape(k_target)`。
  只有一个到期日，期限结构退化成该期 ATM，这是诚实能做到的最大范围。
- **不允许任何静默回退成「一个平坦/最小 IV」**：有效点不足 `degree+2 = 4` 个、`fit_smile`
  失败、拟合出的 ATM IV 非正 —— 都抛 RuntimeError 并说明原因；目标是快照里没有的行权价时，
  报错列出可用行权价。
- 定价时刻由快照自己的 `T` 反推（`_replay_now`：`expiry_dt − timedelta(seconds=T·365·86400)`，
  跨夏令时也精确），同一个文件两次回放给同一个价。
- provenance：`source="snapshot"`、`carry_ib`（`carry_ib_stat="median"`、`carry_ib_n`、
  `carry_ib_mean`）、`q`、`replay_iv_atm` / `replay_smile_points` / `replay_smile_degree` /
  `replay_forward`、`now_source`，以及 `ideal_price` 透传的 `smile_degree / smile_coef /
  smile_n_points / smile_resid / k_target / smile_shift / shape_*`。

**离线数据与 IB 一致的路径只有三条**，选第一条：

| 路径 | 与 IB 的一致性 | 结论 |
| --- | --- | --- |
| 实时取数时录快照、回测回放 | 逐位一致（含 carry 与 IB 模型价） | **采用** |
| 拉 IB 的历史 IV（`whatToShow='OPTION_IMPLIED_VOLATILITY'`） | IV 天然同口径 | 备选：单合约、要 conId、过期合约拿不到 |
| 自己重算 r/q 去凑 | 只保证「一致地错」 | 不做 |

## Alternatives considered

- **把我们的 r/q 注入 IB 的 `calculateOptionPrice`** —— 最强理由：一次消除口径差，继续让 IB
  当权威，也不用改任何默认值。未选：`ib_async` 的签名里没有股息/利率参数，`optPrcOptions`
  是 IB 保留的 `TagValue` 列表、`ib.py:1744` 自己写着 "Unknown"；回复的 `pvDividend` 实测
  `None`。这条路在客户端不存在。
- **靠订正 `KNOWN_DIVIDEND_YIELD` 来对齐** —— 最强理由：一行改动，而且实测那张表确实错了
  （偏高 1.25~2.9 倍）。未选：它只解释得了 4.85% 里的 4.34%，剩下的 0.51% 是 IB 的利率；
  而且改表就是改默认价格，属于需要拍板的决定，另见
  [股息率表全错，q 该取自 IB 的股息排程](../../proposed/architecture/2026-09-18-dividend-assumptions-from-ib.md)
  （QQQ / RTX 跨标的、跨期限的 carry 差值横证也记在那篇）。
- **把希腊字母也换成 IB 回的那一份** —— 最强理由：与 IB 的模型完全同源，最不容易被质疑。
  未选：IB 的 greeks 只在订阅了 model greeks 且行情通的时候才有，盘前/收盘后拿不到，而
  「离线也能复现」正是这个模块要保住的性质。改为让本地希腊字母在 IB 的 carry 下算：同为
  同一个价的导数，且可离线复现。
- **回测直接用 IB 的历史 IV 序列当唯一 IV 来源** —— 最强理由：绕开整个 r/q 问题。未选：
  单合约、需要 conId、过期合约拿不到，也不能覆盖没有历史数据权限的标的；留作备选。
- **回放把每行 `(T, iv_mid)` 当期限结构锚再插值** —— 最强理由：不用新写拟合，直接复用已有的
  期限结构。未选：同一到期日的 `T` 全相等，`term_iv` 的恰定分支只会返回排序后第一个 `v`，
  也就是该到期日**最小的 IV**——整条微笑被丢掉，回放价与请求行权价之间没有任何市场信息。
  实测 RTX 20261016 用这种写法时 K=170 用的是 K=180 的 IV、K≥187.5 全用 0.2324568；
  而拿同一套错锚手搓 `direct` 与 `replayed` 两边对比的自检恒绿，所以自检必须用「已知微笑」的
  合成快照。
- **快照沿用 `IB/sample_data/SPX/*quote*.csv` 的 schema** —— 最强理由：仓库里已经有一份
  期权链快照的列定义（`expiration/strike/right/timestamp/bid/ask`），能少设计一次。未选：
  它是 CSV，与 `IB/MEMORY.md:3`「历史 IB 数据与派生数据集只用 Parquet（优先 Zstd），不许
  建 CSV fallback」冲突；而且缺 IV、carry、IB 模型价这些真正要对齐的列。列定义参照它。

## Consequences

- **收益**：价格与希腊字母不再是两套口径（对齐后 `engine_gap ≈ 0`）；回测有了一条可复现的
  闭环 —— 录一次、回放任意次，数字相同，且回放用的是这条链自己的微笑；`ib_carry` 让
  「我们和 IB 差在哪」变成一张审计表而不是一句「做不到」。注意 `engine_gap ≈ 0` 与
  `carry_residual` 是**构造出来的恒等式**（price_local 用刚反解出的 carry 重算），只证明二分
  收敛，**不是**「模型与 IB 吻合」的证据；可观测的是 carry 的跨行权价离散。
- **代价与已知上限**：
  - `ib_carry` 的取样来自 `params.strikes`（所有到期日的**并集**），所以该到期日不存在的
    行权价会白跑 qualify + 请求（实测 7 个样本里 5 个失败，不影响结果但费 pacing）。
    `_MISSING_STRIKES` 缓存只在 `read_chain` 里用，`ib_carry` 没接。
  - **录制窗口必须在盘中（RTH）**：盘前/收盘后快照里的 `bid/ask/iv_mid` 必然为 null，只有
    carry 可用，回放会按纪律抛「有效 (strike, iv_mid) 不够重建微笑」。
  - `--align-ib` 的 CLI 端到端需要盘中（在线路径要先建锚，而建锚要期权链）；`align="ib"`
    本身的正确性在 API 层用显式 `anchors` 在真 IB 上验证过。
  - 对齐把 `engine_gap` 压成 ~0，等于**抹掉了原来那个「口径差」的信号**。要留住它，看
    `engine_gap_before_align` 与 `ib_assumptions`；没有这两个字段就分不清「真对齐」和
    「两边都算错成一样」。
  - 回放把 `q` 固定成快照里那一刻的反解值：同一天不同期限的 carry 不同（实测 RTX
    20261016 与 20261218 分别是 0.044161 与 0.030340），跨快照比较时不能混用。
  - 目标 `k` 落在回放拟合支撑外时照给结论，但 `shape_extrapolated=True` + `shape_warning`。
  - 两个 notebook 里**保存的** `selfcheck()` 输出早于 carry 相关检查，重跑要等盘中（QQQ 那本
    有行情硬门禁）。
- **重访触发**：`_MISSING_STRIKES` 接进 `ib_carry` 之后请求数降到 ~1/3；若开始用离散股息
  （`F = (S − PV(div))·e^{rT}`），回放的 `q` 应改成 `forward` 覆盖。

## Verification

- `python option_pricing.py --selfcheck` —— 36 条全绿（普通与 `-O` 逐字相同）。本篇对应：
  `carry 反解往返`（解出 x=+0.04400000，真值 +0.04400000，误差 2.31e-11）、`carry 无根 nan`、
  `carry 区间退化`（`implied_carry(0.0, 20.0, 500.0, 0.25, 0.05, 0.042)` → nan）、
  `ib_carry 单行可解`（n_ok=1 → stdev=nan）、`ib_carry 全失败`（抛 RuntimeError 带逐行原因）、
  `快照回放微笑`、`快照格式`（23 列 zstd、schema_version 守卫）。
- **回放复现已知微笑**：合成快照 `iv(k) = 0.22 + 1.0·k²`（7 个行权价跨 ATM 两侧）回放
  K=90/105/120：回放用的 IV == 该行自己的 `iv(k)`（最大误差 5.6e-17）、回放价 == 该行 IV 的
  BS 价（最大误差 7.1e-15）、与「平坦最小 IV」的价差 ≥ 2.76e-02。
- **回放真在拟合，不是逐行直取**：二次 IV 拟合在二次形状上会逐点还原，分不清两者，所以另用
  非二次形状 `iv(k) = 0.22 + 0.35|k| + 0.8k³`（8 个行权价、spot=100、r=0.05、carry_ib=0.038）
  回放 K=108：该行自己的 iv 0.2473010、其余行最小 iv 0.2200000、回放实际用的 iv 0.2406263
  == 独立 `numpy.polyfit(degree=2)` 到 `k_target` 的值（差 3e-16）；回放价 2.223116282 ==
  用该 iv 算的 BS（差 3.6e-15），而用最小 iv 是 1.866904773。
- **真 IB**（Gateway 127.0.0.1:4002）`--carry RTX 20261016 --vol 0.24`：
  K=170 IB 模型价 24.0731 → carry +0.043987；K=180 → 14.8182 → +0.044336；
  `median=+0.044161 stdev=0.000247 n_ok=2 n_failed=5`（失败的 5 个是该到期日不存在的
  行权价）；复现残差 max 2.854e-10 美元；`pvDividend None`。QQQ 5 个到期日、15 个可解行上
  `residual_abs` 最大 1.5e-9 美元，与 RTX 同级。
- `align="ib"` 真 IB：K=165 `engine_gap` −0.392029 → **−2.693e-10**（`carry_ib=+0.043961`、
  `q_aligned=−0.001961`），K=185 → −7.8e-11，K=220 → −2.3e-12；离线路径 `align="ib"` 抛
  RuntimeError；`align="bogus"` 抛 `ValueError: align 只能是 own/ib`。
- **快照真跑**：`record_chain_snapshot` 写 RTX 20261016 + 20261218 → 14 行 × 23 列，
  `carry_by_expiry={'20261016': 0.044161, '20261218': 0.030340}`，`skipped={}`；
  原子替换后无 `.tmp` 残留。补上二次形状的合成 `iv_mid` 后回放 20261016：
  `carry_ib(median)=0.0441606`、`q=−0.0021606`、`F=194.04501`，每个 K 的 `iv_used` == 该行
  自己的 `iv_mid`（K=180 → 14.734926、K=207.5 → 1.199589），两次调用逐位相同；
  K=170/225 落在拟合支撑外 → `shape_extrapolated=True`。未补 iv 的盘前原件回放显式失败：
  `只有 0 个有效 (strike, iv_mid)（exclude_target=True），不够重建微笑：degree=2 至少要 4 个`。
- `_replay_now` 的往返：`year_fraction(expiry, _replay_now(expiry, T)) == T` 由自检守卫，
  录制时刻与到期日分处夏令时两侧时误差为 0。
