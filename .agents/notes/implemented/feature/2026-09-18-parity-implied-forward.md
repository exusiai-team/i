# Agent Note: put-call parity 口径的 forward / carry 估计

Status: implemented

## Problem

`align="ib"` 的 carry 来源一直是**单个** call（或 put）的 IB 模型价二分反解
（`implied_carry`，见 [对齐本地定价到 IB 口径](2026-09-18-align-local-pricing-to-ib.md)）。
它的可识别性判据 `carry_uncertainty = 一个 tick ÷ ∂价/∂carry` 里
`∂价/∂carry = T·spot·e^{(x−r)T}·N(d1)`，深虚/深实处 `N(d1)` 塌缩
（见 [carry 的可识别性、美式提前行权与快照口径](../bug-fix/2026-09-18-carry-identifiability-and-american-premium.md)）。
实测 QQQ 20261016（σ=0.20、spot=716.885）的 K=835：IB 模型价 0.04228、反解出
carry +0.016475、**不确定度 0.051331** → `reliable=False`。这一行的处置是「整行作废」，
而它恰恰是验期限最需要的那一端 —— 深虚行被扔掉，不是因为是坏数据，而是因为
「一个报价 tick 能把 carry 推 5 个百分点」这种数值事实。

两个更深的问题：

1. **单边反解带 σ 的自由度**。call 的价同时依赖 σ 与 F，反解出的 x 随喂进去的 σ 漂：
   实测同一期限在 σ=0.12/0.20/0.30/0.45 下给 0.029339/0.029475/0.028269/0.030170
   （动 0.00190）。审计表里每一行都是「我自己选的那个 σ 下的 carry」。
2. **深虚行的 `reliable=False` 不能告诉调用方「该行偏多少」**。它只说「不可识别」，
   于是深虚端没有任何可用信息，只能看 `carry_median` 这一路。

put-call parity 只暴露 forward：`C − P = e^{−rT}(F − K)` ⇒ `F = e^{rT}(C − P) + K`、
`x = ln(F/spot)/T`。它对 σ 不敏感（实测同一期限 σ=0.10/0.60 给 0.025628/0.026573，
只动 0.00095），而且 `∂(C−P)/∂F = e^{−rT}` 是**恒等式**：敏感度不随 K 或 σ 塌缩。

## Decision

`IB/option_pricing.py` 里有一条 **opt-in** 的 parity 口径（默认路径不走它）：

1. **公开函数 `ib_carry_parity(ib, symbol, expiry, volatility, *, spot=None,
   strikes=None, r=DEFAULT_R, exchange="SMART", trading_class=None, band=0.15,
   max_strikes=7, wait=10.0, max_carry_uncertainty=_MAX_CARRY_TICK_UNCERTAINTY,
   american=False)`**，签名与 `ib_carry` 对齐
   以便逐行对照（行权价挑选也复用同一套 `forward_price(spot, T, r, q=0.0)` 打分 +
   `_even_sample` 等距取样，那里的 q=0 只用于选行权价，不参与定价）。
2. **每个行权价同时取 call 与 put 的 IB 模型价**，同一个 `volatility`、同一个 `spot`
   （IB 的 `calculateOptionPrice` 用我们给的 `underPrice`）；响应先过已有的私有
   `_first_computation()` 归一（ib_async 对未/异常 qualify 的合约返回 **list**）。
   逐行 `forward = e^{rT}(C − P) + K`、`x = ln(forward/spot)/T`。只需要**合约级**调用，
   收盘后/没有期权盘口也能跑（与 `ib_carry` 同一条纪律）。
3. **可识别性用 parity 自己的敏感度**：`∂x/∂(C−P) = e^{rT}/(F·T) =
   1/(spot·T·e^{(x−r)T})`，与 K、σ 都无关。`carry_uncertainty = sqrt(2)·_IB_PRICE_TICK /
   (spot·T·e^{(x−r)T})` —— **sqrt(2) 的理由**：C 与 P 各自有一个报价 tick（0.01 美元），
   两个 tick 相互独立，价差的不确定度按平方和相加是 `sqrt(2)·tick`，不是 `2·tick`。
   `reliable = ok 且 carry_uncertainty <= max_carry_uncertainty`（默认 20bp）。
4. **统计只在 reliable 行上算**（mean/stdev/min/max），代表值是 `carry_median`（与
   `ib_carry` 一致）与新增的 `forward_median`；返回值另有 `forward_rows`（逐行 forward，
   与 `rows[i]["forward"]` 同源）、`n_ok` / `n_reliable` / `n_failed` /
   `reliable_strikes` / `carry_uncertainty_max` / `pv_dividend`。**有 ok 行但一行都
   不可识别 → 抛 `RuntimeError`**（消息说明「parity 在这个期限/行权价组合上不可识别」），
   不退回用不可信的行硬给统计值。
5. **边界显式失败**：`C − P <= −K·e^{−rT}` → 由 parity 得到的 `forward <= 0`、`x` 无定义
   （越界/无解），该行 `ok=False` 并写明原因，**不给端点值**；单行失败（qualify 不到合约、
   IB 没给 `optPrice`、列表响应里没有可用 computation）只让该行失败并带上 IB 的原文原因，
   一行都失败时抛 `RuntimeError`（消息里带 `recent_ib_errors`）。
6. **`price_option` 支持选 carry 来源**：新增关键字 `carry_source: str = "call"`
   （取值 `"call" | "parity"`）。只有 `align="ib"` 时才有意义 —— 别的组合传非默认值
   **抛 `ValueError`**（不静默忽略）。`carry_source="parity"` 时 carry 取 parity 的
   `carry_median`，其余逻辑（`q_aligned`、`engine_gap_before_align`、`carry_residual_*`、
   快照里的 carry 复用）一律不变；provenance 多出 `carry_source` 与 `forward_median`
   （后者只在 parity 路径可得时写），`ib_assumptions` 里也带 `carry_source`。
7. **美式偏差写进 docstring**：parity 是欧式恒等式，IB 给美式期权定价。这不是 bug 是口径，
   所以默认（`american=False`）下 x 的语义明确写成「美式报价下 parity 等效的 r−q」。
   `american=True` 时两条腿分开用美式定价器反解（`carry_call` / `carry_put` / `carry_gap`），见
   [美式定价进模块](2026-09-18-american-pricing-and-early-exercise.md)。

`record_chain_snapshot` / `replay_from_snapshot` / 两个 notebook 都不动
（它们的 carry 仍走 `ib_carry`，快照口径仍是 `carry_median`）。

## Alternatives considered

- **① 继续只用 call 单边反解，不加这条路** —— 最强理由：它已经落地、已经带回
  `carry_uncertainty` / `reliable` 这套判定，调用次数减半（每行只问 IB 一次而不是两次），
  零改动零风险；ATM 附近它确实够用（K=696/706/716/726 的 unc 只有 0.000249~0.000414），
  而 parity 在同一批上给出 0.000256 —— 量级相当，没换来「更好的 ATM 估计」。未选：
  它有两个实证缺点，都不是调参能修的：(a) 深虚行整行作废（K=835 的 unc 0.051331 对
  parity 的 0.000257，差 200 倍），(b) 反解值随喂进去的 σ 漂 0.00190，而 parity 只动
  0.00095。第二条尤其要紧：审计表里的 carry 是「σ 的函数」，跨调用比较时口径不稳。
- **② 自己按 IB 的股息排程算离散股息 PV（`F = (S − PV(div))·e^{rT}`）** —— 最强理由：
  这才是**对的模型**。美式提前行权与离散股息的偏差都来自「用一个连续 q 去套离散现金流」，
  parity 一样绕不开美式的欧式假设（见下面的实测：K=835 的 parity carry 是 −0.015255）。
  排程法是唯一能把 bias 从根上拿掉的路。未选（本轮）：它要读 generic tick 456
  （`nextDate`/`nextAmount` + 12 个月合计，长期限只能外推），还要把「离散 PV」一路接到
  `bs_price` / `ideal_price` / `_build_anchors` 的 q 口径上 —— 那是
  [股息率表全错，q 该取自 IB 的股息排程](../../proposed/architecture/2026-09-18-dividend-assumptions-from-ib.md)
  的 1~4 条，独立的一次改动。parity 先给一条**零额外依赖**的交叉校验通道：parity 与单边反解
  用的是同一批合约级调用，不需要任何新数据源。
- **③ 把 `KNOWN_DIVIDEND_YIELD` 里的 q 订正成 IB 的 `next12Months/spot`** —— 最强理由：
  一行改动，比现在的表准，且有来源可查（实测 RTX/QQQ/SPY/AAPL 全部偏高，比值 1.25~2.9×）。
  未选：它忽略「这一期到底有没有除息日」这个**符号**问题 —— RTX 20261016 之前每个到期日
  期限内都没有除息，正确 q 是 0，订正后仍会残留 −3.14% 的价差（原表 −4.85%）；而且它
  完全不解决 σ 敏感性，也不给 `reliable` 那种逐行判定。
- **把 `"parity"` 设成默认 carry 来源** —— 最强理由：它更稳（与 σ 无关、敏感度不随 K
  塌缩），是这一批实测里唯一在全部 5 个行权价上都能给出 `reliable=True` 的口径，作为默认
  能让所有人都受益。未选：默认改口径是一次独立拍板（下游 notebook 的既有数字会全变），
  而且它每行要两倍合约级调用、深虚行的 bias 反而更大（K=835 的 `x_parity=−0.015255`
  离 median 0.026255 有 4 个点）—— 默认值保持 `"call"`。
- **parity 的 tick 也按 1·tick 算（不用 sqrt(2)）** —— 最强理由：这样 parity 在同一批上的
  unc 会与单边 ATM 完全可比（0.000182 量级），看起来更漂亮。未选：C 与 P 是两个独立的
  报价，各自舍入一次，误差按平方和相加；乘 1 等于假装两腿的 tick 是同一个误差，会低估。
  宁可让阈值判定偏保守。
- **把 parity 的结果也塞进 `record_chain_snapshot` 的 `carry_ib` 列** —— 最强理由：快照是
  回测的唯一真相源，多一列 parity carry 就能对比两种口径。未选：快照是**已落盘的
  契约**（23 列 + `schema_version` 守卫），加列要升版本、旧文件读不了；parity 现在先在
  内存里做对照，落盘等「哪个口径当默认」拍板后一起改。

## Consequences

- **收益**：深虚行不再整行作废。实测 K=835 的 `carry_uncertainty` 从单边的 0.051331 降到
  parity 的 0.000257（`reliable` 由 False 变 True），于是「行被扔掉」和「行不可信」分成
  了两件可观测的事。`x` 也不再是 σ 的函数（实测 σ=0.10/0.60 的差 1.08e-14，见 Verification）。
- **代价**：每个行权价两次合约级调用（`ib_carry_parity` 的运行时间是 `ib_carry` 的两倍量级）。
  返回值比 `ib_carry` 多 `forward_median` / `forward_rows`（`reliable_strikes` 等统计键同名同义），
  行里多 `call_price` / `put_price` / `call_iv` / `put_iv` / `forward`。
- **口径互不取代**：parity 的 `x` 与单边反解的 `x` 是**两种不同偏差下的**估计 —— 单边偏高
  （美式 call 的提前行权价值），parity 居中，put 单边偏低。实测同一批 K=696/716/726：
  `x_call` +0.030202/+0.028234/+0.030164、`x_parity` +0.028283/+0.026255/+0.024680
  （put 侧见前一篇 bug-fix 笔记）。所以**parity 不是「更准的 carry」**，它是「更稳的
  forward」；要 IB 真正的 r−q 还得走排程法（alternatives ②）。
- **已知上限**：`reliable=True` 只说明**数值上**可识别，不说明**模型上**无偏。K=835 就是
  反例：`reliable=True` 而 carry 是 −0.015255（离 median 0.026255 差 4 个点），因为 IB 给
  的是美式价而 ITM put 含提前行权价值（P=118.61、K=835 深实值）。这也是把
  `∂x/∂(C−P)` 写成闭式而不做数值差分的原因：判据要能分开这两种失败。
- **默认路径不碰 parity**：`carry_source="call"` 时 carry 仍是 `implied_carry` 单边反解，
  provenance 里没有 `forward_median`。
- **美式与离散股息**：`american=True` 把 K=835 判成 `reliable=False`，近 ATM 五行
  `carry_call_median = 0.030134`、`carry_put_median = 0.025259`，剩下 49bp 的腿间缺口来自
  期内离散股息还没喂进美式定价器（数字见
  [美式定价进模块](2026-09-18-american-pricing-and-early-exercise.md)）。要收掉它走排程法
  （alternatives ②），而不是继续在连续 q 里找补偿。

## Verification

- **自检**：`python option_pricing.py --selfcheck` 当前 36 条全绿（`-O` 同样），其中本篇
  对应两条：
  - `parity 反解往返`：x=+0.04400000（真值 +0.04400000，误差 1.35e-15／普通、2.39e-15／-O），
    并断言 `forward_median == spot·e^{xT}`（<1e-6）与「两腿用同一个 σ、同一个 spot 取价」。
  - `parity 与 σ 无关`：σ=0.10 → x=+0.04400000、σ=0.60 → x=+0.04400000，
    差 1.08e-14（普通）／1.66e-14（-O），阈值 1e-6。桩用模块自己的 BS（`q = r − x_true`）
    造两腿的价，全靠离线 stub，不发任何请求。
- **真 IB 实测**（2026-09-18，QQQ 20261016，σ=0.20，spot=716.885 **显式传入**，
  clientId 136，Error 10197 期间只走合约级调用）：

  新口径 `ib_carry_parity`（T=0.07705515）：

  | strike | C（IB 模型价） | P（IB 模型价） | forward | carry | carry_uncertainty | reliable |
  | --- | --- | --- | --- | --- | --- | --- |
  | 696 | 29.360257 | 6.983739 | 718.449053 | +0.028283 | 0.000256 | True |
  | 706 | 22.761238 | 10.393042 | 718.408288 | +0.027547 | 0.000256 | True |
  | 716 | 17.081012 | 14.751756 | 718.336806 | +0.026255 | 0.000256 | True |
  | 726 | 12.506183 | 20.231508 | 718.249633 | +0.024680 | 0.000256 | True |
  | 835 | 0.041838 | 118.614653 | 716.042825 | **−0.015255** | 0.000257 | **True** |

  `carry_median=0.026255`、`carry_mean=0.018302`、`carry_stdev=0.018809`、
  `carry_min=−0.015255`、`carry_max=0.028283`、`carry_uncertainty_max=0.000257`、
  `forward_median=718.336806`、`n_ok=n_reliable=5`、`n_failed=0`。

  旧口径 `ib_carry`（同一连接、同一 spot、T=0.07705520）：

  | strike | IB 模型价 | carry | carry_uncertainty | reliable |
  | --- | --- | --- | --- | --- |
  | 696 | 29.360257 | +0.030202 | 0.000249 | True |
  | 706 | 22.761238 | +0.030071 | 0.000285 | True |
  | 716 | 17.081012 | +0.028234 | 0.000338 | True |
  | 726 | 12.506183 | +0.030164 | 0.000414 | True |
  | 835 | 0.041838 | +0.016039 | **0.051874** | **False** |

  `carry_median=0.030117`、`carry_mean=0.029668`（只算 reliable 行）、
  `carry_stdev=0.000957`、`n_ok=5`、`n_reliable=4`。
  **两条路的 call 模型价逐行完全相同**（29.360257 / 22.761238 / 17.081012 / 12.506183 /
  0.041838）—— 桩与实跑都确认了 parity 用的是同一批 IB 报价，只是多取了一条 put 腿。
  本轮 T=0.0770552 比前一笔记记的 0.0773 略短，所以旧口径的 carry 在小数第五位漂了约
  3e-5（当时 0.030230/0.030093/0.028263/0.030185、mean 0.029693、median 0.030139），
  机制不变。

  **深虚行上 parity 是否比单边更可用？是，但只解决了一半**：K=835 的
  `carry_uncertainty` 从 0.051874 降到 0.000257（阈值 20bp），`reliable` 由 False 变 True —
  「一个 tick 把 carry 推 5 个百分点」这件事在 parity 上不存在了，因为
  `∂x/∂(C−P) = 1/(spot·T·e^{(x−r)T})` 与 K 无关。但同一行的 carry 本身是 **−0.015255**，
  离 `carry_median` 0.026255 差 4 个百分点 —— 这部分不是噪声，是 IB 的美式定价
  （K=835 的 put 深实值、P=118.61 含提前行权价值）。所以 parity 的价值是**把「数值不可
  识别」与「模型偏差」分成两件可观测的事**，不是「让深虚行变准」。
- **`price_option(align="ib", carry_source="parity")` 的离线接线测试**（桩，不连 IB）：
  默认路径完全不碰 parity（`carry_ib=0.042000`、`carry_source="call"`、provenance 里没有
  `forward_median`）；parity 路径取 `carry_median=0.025` → `q_aligned=0.017`、
  `price_local` 用该 `q_aligned` 重算、provenance 里 `carry_source="parity"` 且
  `forward_median=101.5`；`align="own" + carry_source="parity"` 与
  `carry_source="bogus"` 都抛 `ValueError`；parity 内部抛错时异常原样冒到调用方。
  **端到端 `price_option` 仍未真跑**：10197 挡住期权盘口 → 没有 IV → `price_option`
  在 `_price_with_engine` 之前就退回不了；这一步缺的是「读期权盘口拿 IV」，
  与 parity 无关（同前一篇 bug-fix 笔记）。

### 美式定价对 parity 统计的影响

`american=True` 把 parity 的两条腿分开反解（`carry_call` / `carry_put`），落地方案见
[美式定价进模块](2026-09-18-american-pricing-and-early-exercise.md)。对上面那张表的直接后果：

- **深实值那一行不再污染统计**：K=835 在欧式路径下是 `reliable=True` 却偏差 4 个点
  （carry −0.015308），在美式路径下被正确判成 `reliable=False`，中位数从 0.025426 回到
  0.027464（美式）/ 0.026214（欧式可识别五行）。
- 近 ATM 五行给出 `carry_call_median = 0.030134`、`carry_put_median = 0.025259`、
  `carry_gap_median = 0.004899`。这 49bp 的腿间缺口**不是美式**（美式已经算进去了），
  而是**离散在期股息还没喂进美式定价器**：独立 CRR 离线反解，连续 q 下两腿差 +0.004078，
  加上 0.81349 那笔离散股息后收到 **+0.000925**，两腿收敛到 **0.044549 / 0.043624**
  （≈ 独立测出的 `r_IB = 0.044299`）。这解释了本笔记第 4 条「单一连续 q 的天花板」剩下的那一截。
- 因此下一步是明确的：把**期内离散股息**接进这条路径（`q="ib"`，见
  [股息率表全错，q 该取自 IB 的股息排程](../../proposed/architecture/2026-09-18-dividend-assumptions-from-ib.md)），
  而不是继续在连续 q 里找补偿。