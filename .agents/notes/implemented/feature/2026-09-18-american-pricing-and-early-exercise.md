# Agent Note: 美式定价进模块：深实值 put 的 parity 偏差用数学解决，不滤行

Status: implemented

## Problem

IB 的 `calculateOptionPrice` 给的是**美式**价（美股个股/ETF 期权本来就可提前行权），
而模块里只有欧式 BS 与欧式 parity。于是两条路都错：

1. `ib_carry_parity()` 的恒等式 `F = e^{rT}(C − P) + K` 把 put 的**提前行权溢价**读成
   forward 的下移。实测 QQQ 20261016（σ=0.20、spot=716.885）的 K=835：IB 的 put
   118.615543、call 0.041096 → 反解 carry **−0.015308**，而近 ATM 五行是 0.022688~0.028243。
   同一行「数值上可识别」（parity 的不确定度 0.000257，`reliable=True`）却**偏差 4 个点**：
   这是模型不一致，不是数据噪声（见
   [carry 的可识别性、美式提前行权与快照口径](../bug-fix/2026-09-18-carry-identifiability-and-american-premium.md)）。
2. 「本地与 IB 的价差来自股息/利率口径」这句话因此**没法收口**：剩下的那一截是美式，
   拿欧式模型比下游链（微笑、留一、锚）时它被算进「口径差」里，谁也不知道分给谁。

用户对第 1 条的处置给得很明确：**用美式定价数学解决，不许用「只取 put OTM 的行」滤掉**
（最省事的那条路见 Alternatives）。

## Decision

1. 新增 `american_price(spot, strike, T, r, q=0.0, sigma=..., right="C", *, method="baw",
   dividend=None, div_time=None, n_steps=400) -> (price, info)`：
   * `method="baw"`（默认）：Barone-Adesi–Whaley 二次近似，闭式、快；
   * `method="tree"`：CRR 树，向后归纳每步取 `max(内在价值, 继续持有)`；
   * 单笔离散现金股息 `dividend` + `div_time`（必须 `0 < div_time < T`）走 **escrowed** 口径：
     标的价换成 `spot − PV(D)`；树在**除息日之前**的每一层把未发股息的 PV 加回行权价值
     （`A_t = D·e^{−r(div_time−t)}`），所以**看得见「除息日前提前行权」**；BAW 不吃这一项，
     由 `dividend_model="escrowed"` + `info["note"]` 显式标出，不是静默降级；
   * 两条**精确**退化（不是近似）：call 的 `q <= 0`、put 的 `r <= 0` → 美式 = 欧式；
   * 提前行权区里价 = 内在价值、`delta = ±1`、`gamma = vega = theta = 0`、`exercise_region=True`；
   * 失败一律显式：非有限输入 / `right`、`method` 非法 / `div_time` 越界 / `n_steps < 1` →
     `ValueError`；BAW 在 `r <= 0` 时 `kq = 1 − e^{−rT}` 退化 → 也抛 `ValueError`
     （指路 `method="tree"`），不返回端点值。
2. 新增 `implied_carry_american(...)`：与 `implied_carry` 同形，定价器换成美式。区间外、
   两端同号、区间退化、`T<=0`/`sigma<=0` → **nan**，不返回端点值；定价器自己抛异常的 x
   当作「这个 x 上没有价」，由括号判定去处理。
3. `ib_carry_parity(..., american=False)`（**opt-in，默认 False = 欧式 parity 路径**，见
   [put-call parity 口径的 forward / carry 估计](2026-09-18-parity-implied-forward.md)）：打开后
   逐行同时反解两条腿的 `carry_call` / `carry_put`，`carry = 两者均值`、
   `carry_gap = carry_call − carry_put`；可识别性用美式的 `∂价/∂x`（数值中心差分，
   步长 `_AM_CARRY_SENS_H`）；返回多 `american`、`carry_call_median` / `carry_put_median` /
   `carry_gap_median` / `carry_bounds`，行里多 `carry_call` / `carry_put` / `carry_gap` /
   `parity_forward`。**默认路径一个键都不变。**
4. 默认值：`american=False`、`method="baw"`，`DEFAULT_R`/`KNOWN_DIVIDEND_YIELD` 不因美式而变。
   把美式设成默认、以及把离散股息接进 parity 路径，都是另一次改动（见 Consequences 末条）。

## Alternatives considered

- **只取 put OTM 的行（`K <= spot`）算 parity** —— 最强理由：一行条件就能让 K=835 的偏差
  消失，而且近 ATM 五行的 F 极差本来就只有 0.199 美元（0.028%），短期上够用；这是最便宜的路。
  未选：它删的是**不可识别的行**，不是解决偏差。深实值行是真实数据，删掉等于承认模型在那一端
  没有定义域；偏差会换一种形式回来（IB 的 call/put 模型价在深虚处同样不可识别）。用户点名否决。
- **把 K=835 的读数当「IB 的 forward 就是 716.04」** —— 最强理由：parity 是恒等式，IB 自己的
  call/put 价确实满足它，读数是市场信息。未选：一个不能同时兼容「近 ATM 五行 F≈718.3」与
  「深实值行 F=716.0」的数不是 forward，是两套模型混用后的残差。
- **只写 BAW，不写树** —— 最强理由：闭式、快（反解一次约 0.03 s，树是 90 s）、业界标准近似，
  且自检实测 BAW 与树在 ITM/OTM put 上最大差只有 9.70e-04。未选：BAW 的「提前行权边界只由
  一个临界价 S\* 决定」丢掉了 `S*(t)` 的时间依赖，于是**在有离散股息时结构性看不见除息日前
  行权**：自检里 `S=K=100、T=0.5、r=0.042、σ=0.25、D=2、div_time=0.25` 一格
  tree 7.015980 vs BAW 6.949928，差的 0.0661 全是那一项。IB 用的正是离散股息，所以两条都要有。
- **Leisen-Reimer / 有限差分 / Longstaff-Schwartz** —— 最强理由：LR 收敛更快、有限差分能直接吃
  多笔股息、LS 能处理路径依赖。未选（本轮）：CRR 已与独立实现核到 1e-4，`n_steps=400` 的单合约
  O(n²) 够用；多笔股息只是「每笔一个 escrowed 加法」，等真要用再动。
- **继续欧式 + 把溢价当残差写进审计** —— 最强理由：不动定价数学，只在 provenance 里写「深实值行
  不可用」，零风险。未选：那等于承认模块算不出 IB 的价，而美式价本身就是要交付的「理想价格」
  的一部分。

## Consequences

- **能复现 IB 的美式价了**：QQQ 20261016 K=835 的 put，用 `r=0.0443`、`q=0`、
  `dividend=0.81349`、`div_time=3/365`、`method="tree"` 得 **118.6223**，IB 是
  **118.615543**，差 **0.0123 美元（0.01%）**。同一格欧式 BS 只有 116.1314（IB 高 2.48 美元）。
- `american=True` 把 K=835 那行标成 **`reliable=False`**（不再进中位数），近 ATM 五行给
  `carry_call_median = 0.030134`、`carry_put_median = 0.025259`、`carry_gap_median = 0.004899`。
- 那 49bp 的腿间缺口**不是美式**（美式已经算进去了），而是**离散在期股息还没喂进美式定价器**：
  用独立 CRR 离线反解，连续 q 下两腿差 +0.004078；加上 0.81349 那笔离散股息后差收到
  **+0.000925**，两腿分别收敛到 **0.044549 / 0.043624** —— 与另一条完全独立的路径（深 ITM、
  寿命内无除息的 call 自洽反解）测出的 `r_IB = 0.044299` 只差 +25bp / −68bp。这两条路的交叉
  验证是本轮最强的口径证据。
- 代价：`tree` 是 O(n_steps²) 时间与内存；vega/theta 两条分支都是数值中心差分，在提前行权
  边界处会跳（口径，不是 bug，已写进 docstring）；`american=True` 逐行反解两条腿，比旧路径贵一倍。
- 公开面：`american_price`、`implied_carry_american` 在 `__all__` 里；自检有三条对应检查
  （`美式树 vs 欧式 BS`、`美式 BAW vs 树`、`美式 >= 欧式`）。
- **没覆盖的部分**：`ib_carry_parity(american=True)` 与 `price_option` 还不吃「期内离散股息」
  （`american_price(dividend=, div_time=)` 已支持单笔，缺的是 tick 456 的股息排程与 `q="ib"`），
  所以上面那 9bp 的残差还在；默认值仍是 `DEFAULT_R = 0.042`（实测 `r_IB ≈ 0.0443`）与静态股息率表。
  这两件见 [股息率表全错，q 该取自 IB 的股息排程](../../proposed/architecture/2026-09-18-dividend-assumptions-from-ib.md)，
  改默认要单独拍板。

## Verification

- 自检 36 条全绿：普通运行、`-O`、`--selfcheck` CLI 三条路径都跑过；`python -O` 下无 `assert`
  被跳过导致的漏检（检查项全部用显式比较，不用 `assert`）。
- **独立实现对照**（从零写的 CRR，不 import 模块）：5 个用例 × 2 种 method，
  `method="tree"` 逐格吻合到 `<= 1e-4`（含深 ITM put + 离散股息、OTM put + 离散股息、
  无股息深 ITM call）；`method="baw"` 在带离散股息的深 ITM put 上 +0.3058（结构性，已文档化）、
  OTM 上 +0.0070。
- **反解往返**：`implied_carry_american` 在 BAW 下往返误差 −2.66e-13、树 −1.12e-05（`n_steps=300`
  的步长离散化），带离散股息的树 −1.95e-04；区间外/价 0/T=0 三种退化都返回 `nan`。
- **真 IB 对照**（clientId 144、2026-09-18 盘中、只走合约级调用，不受 10197 影响）：

  | K | IB call | IB put | `american=False` carry | `carry_call` | `carry_put` | `gap` | reliable |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | 696 | 29.336531 | 6.966466 | +0.028243 | +0.030158 | +0.025259 | +0.004899 | True |
  | 706 | 22.736025 | 10.374226 | +0.027507 | +0.030036 | +0.025426 | +0.004610 | True |
  | 716 | 17.055070 | 14.732148 | +0.026214 | +0.028190 | +0.026739 | +0.001451 | True |
  | 726 | 12.481279 | 20.212855 | +0.024638 | +0.030134 | +0.023221 | +0.006914 | True |
  | 735 | 9.150423 | 25.960250 | +0.022688 | +0.030818 | +0.021403 | +0.009414 | True |
  | 835 | 0.041096 | 118.615543 | **−0.015308** | +0.015274 | −0.015393 | +0.030667 | **False** |

  欧式路径里 K=835 是 `reliable=True` 却偏差 4 个点；美式路径里它被正确判成不可靠，
  中位数因此从 0.025426 回到 0.027464（美式）/ 近 ATM 五行中位 0.026214（欧式可识别行）。
- 默认 `american=False` 路径不受影响：parity 的两条自检（`parity 反解往返`、`parity 与 σ 无关`）
  照旧全绿。