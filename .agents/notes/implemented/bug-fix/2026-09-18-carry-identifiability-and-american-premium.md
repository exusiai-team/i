# Agent Note: carry 的可识别性、美式提前行权与快照口径

Status: implemented

## Problem

`align="ib"` 的机制是「用 IB 模型价反解出一个等效 `x = r − q`，再拿它喂本地 BS」
（见 [对齐本地定价到 IB 口径](../feature/2026-09-18-align-local-pricing-to-ib.md)）。
落地后发现四个问题，都会让结果**看起来能用但其实是错的**：

1. **反解出的 carry 有时在数值上不可识别**。carry 只通过 forward 影响价，
   `∂价/∂carry = T·spot·e^{(x−r)T}·N(d1)` 在深虚/深实处趋近 0。IB 模型价是
   两位小数（一个 tick = 0.01 美元），所以同一个「1 tick 的舍入」在 ATM 只等价于
   几个 bp 的 carry，在深虚处却能等价于 5% 的 carry。实测 QQQ 20261016
   （σ=0.20、spot=716.885）的 K=835：IB 模型价只有 0.042277，反解出
   carry=0.016475、**不确定度 0.051331**；而同一批的 K=696 不确定度只有
   0.000249。`ok=True` 本来只表示「二分收敛了」，它对这些行照样是真话。
2. **统计被这些行污染**。上面那 5 行一起平均得 0.027049，只用可识别行
   （K=696/706/716/726）是 0.029693 —— 一个深虚行把代表值拖低 9%。
   `n=1` 的期限上更糟：唯一那一行如果不可识别，统计量整个没有意义。
3. **同一份快照两个口径**。`record_chain_snapshot` 落的 `carry_by_expiry` 记的是
   `carry_mean`，而 `replay_from_snapshot` 回放时按该列取**中位数** —— 录的时候
   和读的时候对同一列用了不同统计量。
4. **IB 的响应形状没归一**。ib_async 在合约未合格/异常时会返回 `list` 而不是
   computation 对象，调用方写 `resp.optPrice` 会 `AttributeError` —— 一个
   「没有这个行权价」的正常情况变成崩溃，且崩在解析层，丢掉 IB 的原文错误。

另外，之前把「carry 的跨行权价离散（约 ±0.002）」当成「IB 用离散股息模型的证据」，
这个归因是错的：离散至少有两个来源，一个是上面的数值可识别性，一个是 IB 给
**美式**期权定价带来的提前行权价值。

## Decision

在 `IB/option_pricing.py` 里做四件事，语义只加不改（`ok` 的含义保持原样）：

1. **逐行给出可识别性**：`carry_uncertainty = _IB_PRICE_TICK / sensitivity`，
   `sensitivity` 用闭式 `T·spot·e^{(x−r)T}·N(d1)`（不用数值差分，避免再引入一个
   步长误差）。`reliable = ok 且 carry_uncertainty <= max_carry_uncertainty`
   （参数，默认 `_MAX_CARRY_TICK_UNCERTAINTY = 0.002`，即 20bp）。
2. **统计只在 reliable 行上算**：`carry_mean` / `carry_stdev` / `carry_min` /
   `carry_max` / `residual_*` 都只覆盖 reliable 行；新增 `n_reliable`、
   `carry_uncertainty_max`、`reliable_strikes`。**有 `ok` 行但一行都不可识别时抛
   `RuntimeError`**（「carry 在这个期限/行权价组合上不可识别（∂价/∂carry 太小）」），
   不给一个「算出来了但其实没意义」的数字。代表值用 `carry_median`。
3. **快照口径统一为 `carry_median`**：`record_chain_snapshot` 写的就是回放要读的
   那个统计量；该列为 nan 时不写，并在返回值的 `notes[expiry]` 里说明原因。
4. **`_first_computation()` 归一 IB 响应**：`list`/`tuple` → 第一个 `optPrice`
   非 `None` 的元素；`[]` / `None` / 全无价 → `None`。失败行的错误文案改成
   「IB 返回了 list…」，成功行照常反解。

同时把「离散」的正确说法写进模块头与 `ib_carry` 的 docstring：它有两个来源 ——
可识别性（数值）与美式提前行权（模型），别当噪声忽略。

## Alternatives considered

- **只把统计量换成中位数，不做可识别性判定** —— 最强理由：中位数本来就抗尾部污染，
  上面那个 K=835 对中位数几乎无影响（0.030139），一行代码就能收工。未选：中位数只是
  掩盖，`reliable` 缺位时调用方拿到的是一个**看起来可用**的 carry，无从知道它 ±5%；
  而且 `n_ok=1` 的期限上中位数正是被污染的那一个。判定必须显式。
- **用过 band（`|ln(K/F)| <= band`）过滤深虚/深处** —— 最强理由：`band` 已经是现成参数，
  不需要算敏感度，改一个数就能用。未选：可识别性不是「离 ATM 多远」的单调函数，它随
  T、σ、spot 一起变 —— 同一个 band 在 3 周期权上全部可用，在 3 天的期权上可能全部不可
  识别。判据必须是「这一行的价对 carry 有多敏感」，几何距离只是它的一个粗糙代理。
- **改用 put-call parity 反解 forward（`x = ln((e^{rT}(C−P)+K)/S)/T`）** —— 最强理由：
  它只需要 forward，与 σ 无关：实测 QQQ 20261016 在 σ=0.10/0.60 下给
  0.025628/0.026573（动 0.00095），比 call 单边反解（σ=0.12/0.20/0.30/0.45 →
  0.029339/0.029475/0.028269/0.030170，动 0.00190）稳一倍，同时天然避开
  可识别性问题。未作为本判定的替代：它要同一行权价的 call 与 put 两个模型价，审计结构不同；
  它作为并列的 opt-in 口径另行落地，见
  [put-call parity 口径的 forward / carry 估计](../feature/2026-09-18-parity-implied-forward.md)。
- **在这次修复里顺便把美式提前行权也建模（BAW / 二叉树）** —— 最强理由：`x_call > x_parity > x_put`
  说明 IB 在做美式定价，不建模就带着系统性 bias，而这正是「离散」的另一半。未并入本判定：
  美式定价器是独立的一块定价数学，与「这一行的数能不能信」是两件事；本判定只负责把它
  **识别出来**（可识别行 + 中位数），不让它冒充噪声。定价器本身见
  [美式定价进模块](../feature/2026-09-18-american-pricing-and-early-exercise.md)。
- **`list` 响应直接抛错** —— 最强理由：显式失败最安全，符合本模块「不许静默降级」的纪律。
  未选：实测 list 响应正是「该到期日没有这个行权价」这类**预期**情况，抛错会把正常的
  缺行权价变成整次调用崩溃；归一到「第一个有价的 computation」既保住成功行，又让失败行
  带上 IB 原文错误。
- **提高 `_IB_PRICE_TICK`／改阈值来「容错」** —— 最强理由：把 20bp 调宽就不会频繁报
  「不可识别」，调用方少踩异常。未选：tick 是 IB 的报价精度（客观事实），阈值放宽只会让
  更不可识别的行混进统计；要调就显式传 `max_carry_uncertainty=...`，让调用方自己承担。

## Consequences

- **收益**：`ib_carry` 的输出不再要求调用方「自己猜哪几行能信」；代表值（中位数）与
  可识别性（`reliable_strikes` / `carry_uncertainty_max`）都在返回值里。快照录与放
  同口径，回放不再因为统计量不同而与录制时刻的结论有偏差。
- **代价与语义变化**：`carry_mean` 的含义变了 —— 它只描述可识别的那部分行，不再是
  「全部行的平均」，所以**不能直接与旧输出比大小**（同一批行：旧 mean 0.027049、
  新 mean 0.029693）。`n_ok` 与 `n_reliable` 不再相等，看统计时必须看后者。
  新增三个键与一个参数，`ok` 的语义保持原样。
- **已知上限**：20bp 阈值是**拍的**，不是从市场数据推出的；它只保证「一个 tick 引起的
  carry 误差不超过 20bp」。`ib_carry` 本身仍用欧式 BS 反解，所以即使全部行可识别，
  它的 carry 也不是 IB 的 `r − q`，而是「能让本地欧式 BS 复现 IB 价位的那一个 r − q」；
  分腿的美式反解只在 `ib_carry_parity(american=True)` 里（见
  [美式定价进模块](../feature/2026-09-18-american-pricing-and-early-exercise.md)：
  K=835 在美式路径下 `reliable=False`，剩下的腿间缺口来自期内离散股息还没喂进定价器）。
  极短期限上 T 本身（到 16:00 ET 的年化时间，0DTE 给几小时）会被 cast 放大 ——
  QQQ 20260918 那格 2.10% 的差就不是股息造成的（T=0.00056 时 q 的影响只有 0.0026 美元）。
- **重访触发**：`price_option` 的 `carry_source` 默认仍是 `"call"`（即本判定）；若默认改成
  `"parity"`，本判定的角色降级为交叉校验。若要让 `align="ib"` 直接对齐美式价，先决定是
  「继续反解欧式 carry」还是「`price_option` 改走美式定价器」。

## Verification

- **自检**：`python option_pricing.py --selfcheck` 36 条全绿（普通与 `python -O`），本篇对应
  两条：`ib_carry 深虚不可识别`（合成 stub：K=766、IB 价 0.00500、解出 0.043205、
  unc=0.0561 → `reliable=False`，进统计的只有 `reliable_strikes=[100.0]`、`carry_mean` 仍为
  真值 0.044）与 `ib_* 的 list 响应`。
- **真 IB 实测**（2026-09-18，QQQ 20261016，σ=0.20，spot=716.885 显式传入，
  `n_ok=5` / `n_reliable=4`）：

  | strike | IB 模型价 | carry | carry_uncertainty | reliable |
  | --- | --- | --- | --- | --- |
  | 696 | 29.374273 | +0.030230 | 0.000249 | True |
  | 706 | 22.776131 | +0.030093 | 0.000285 | True |
  | 716 | 17.096337 | +0.028263 | 0.000338 | True |
  | 726 | 12.520894 | +0.030185 | 0.000414 | True |
  | 835 | 0.042277 | +0.016475 | **0.051331** | **False** |

  `carry_mean=0.029693`、`carry_median=0.030139`、`carry_stdev=0.000955`、
  `carry_uncertainty_max=0.000414`；把 K=835 一起平均则是 0.027049（这就是旧口径
  被污染的量级）。`residual_abs=6.84e-10`、`residual_pct=5.5e-11`
  （构造性恒等式，只说明二分收敛，不说明与 IB 吻合）。
- **与美式证据相互印证**：同一期限上 `x_call > x_parity > x_put`（K=716：
  0.028263 / 0.026295 / 0.0240），且 QQQ 20260921（除息日前 3 天）的 parity carry 随
  行权价从 +0.029163 单调到 −0.066812 —— 这是提前行权的可辨识特征，也是「不能把
  离散当噪声」的直接证据。
- **快照口径**：自检里 `快照回放微笑` 与 `快照格式`（23 列 zstd、schema_version 守卫）
  全绿；`record_chain_snapshot` 与 `replay_from_snapshot` 都用 `carry_median`。
- **IB 侧环境说明**：本次实测期间 IB Gateway 持续返回 Error 10197（「同时存在多个真实
  账户交易会话时无法获得市场数据」），股票行情取不到（`read_spot` 给 nan），但
  **合约级调用（`calculateOptionPrice`）一直可用**，所以上面的数字是显式传 spot 得到的。
  端到端 `price_option(..., align="ib")` 仍缺「读期权盘口拿 IV」这一步。