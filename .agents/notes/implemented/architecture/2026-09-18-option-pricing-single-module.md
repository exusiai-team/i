# Agent Note: 期权定价收敛为一个模块、一个入口

Status: implemented

## Problem

「拿到某期权的实时理想价格」这件事在 `IB/` 下没有单一入口。同一套数学散在多处：
`illiquid_pricing.py`、`iv_anchor.py`、`rtx_price.py` 三个模块，加上 `0824.ipynb`、
`datagetib.ipynb` 等 notebook 里各抄一份 Black-Scholes，合计 5 份 BS、4 份 IV 反解、
4 份 `ib_async` 补丁。口径不一致是必然结果，而且三处已知分叉：

1. `vega` 有的按「每 1.00 波动率」、有的除以 100，同一个希腊字母差两个数量级。
2. 期限 `T` 用日期差计算，同日到期（0DTE）得到 0，直接抛异常 —— 而 0DTE 恰恰是
   流动性最好、最需要定价的一档。
3. 微笑直接覆盖 IV 的水平项，导致 `flat_vol` 与 `flat_var` 输出完全相同的价，
   期限结构成了死代码。

调用方要自己拼「IV 从哪来」，每个 notebook 各拼一套，改一处口径要改五处。

## Decision

`IB/option_pricing.py` 是这份期权定价代码的唯一实现，入口是**一个函数**：

```python
from option_pricing import price_option
q = price_option("RTX", "20261016", 200.0, "C")   # 一次调用，实时取数
q.price, q.iv, q.bid_ask(), q.provenance
```

`price_option` 返回 `Quote`（`price` / `iv` / `delta` / `gamma` / `vega` / `theta` /
`und_price` / `engine` / `provenance` / `band`）。`provenance` 是审计入口，`source`
说明这次 IV 实际走了哪条路：

1. **目标期权自己的实时 IV** —— 前提是双边盘口存在且 `rel_spread <= max_rel_spread`。
   薄合约的盘口常是「过时且很宽」，那不是信息。
2. **锚 + 期限结构 + 实测微笑** —— 目标自己的报价不进入计算，IV 全部来自其他合约的
   市场价，因此没有循环论证。

**水平与形状严格分离**：水平来自锚到期日的 ATM IV 与期限结构（`term_iv`，默认
`term_mode="auto"`：能夹住就用总方差插值）；形状来自锚链实测微笑相对 ATM 的位移
（`Smile.shape(k=0)==0`），两者不再互相覆盖。微笑阶数默认二次，判据是「误差与系数稳定性两头
一起看」，读法见 [留一验证的两张表与系数稳定性判据](../testing/2026-09-18-loo-evidence-bands.md)；
这个默认值本身可讨论，不该只靠一次快照定。

**引擎默认 `engine="auto"`**：IB 服务端模型为准，同时本地 BS 并行算一份，差额记在
`provenance` / `Quote.engine_gap` 里。做不到两者一致是实测结论，不是偏好；偏差的量级与原因见
[IB 引擎自带一套 r/q，默认引擎返回的价格偏离市场](../../proposed/architecture/2026-09-18-ib-engine-own-r-q-assumptions.md)。

**统一口径**（不再有第二套）：`vega` 每 1.00 波动率、`theta` 每日、
`T` 由 `'YYYYMMDD'` 映射到当日 16:00 ET 的年化时间（365 天日历，0DTE 给几小时的正数）。
`__all__`（30 个名字）列的是主要公开入口；`recent_ib_errors()` 供调用方解释「为什么没有行情」。
`replay_from_snapshot` 不带下划线、可直接 import，但不在 `__all__` 里。

**文件按节组织**：§1 期限、§2 BS 与 IV 反解、§2.5 美式定价、§3 微笑、§4 期限结构、
§5 Quote、§6 离线定价、§7 IB 接入、§8.5 carry 反解、§8 入口 `price_option`、
§9.5 快照、§9 留一验证、§10 自检、§11 命令行。半节号是后加的能力，没有重排编号。

在这个入口之上的各项能力与约束各有一篇：

- 与 IB 对齐口径、快照回放：[本地定价对齐 IB 的 carry，回测只回放快照](../feature/2026-09-18-align-local-pricing-to-ib.md)
- carry 的可识别性：[carry 的可识别性、美式提前行权与快照口径](../bug-fix/2026-09-18-carry-identifiability-and-american-premium.md)
- parity 口径的 forward：[put-call parity 口径的 forward / carry 估计](../feature/2026-09-18-parity-implied-forward.md)
- 美式定价：[美式定价进模块](../feature/2026-09-18-american-pricing-and-early-exercise.md)
- 审计字段与边界：[定价模块的加固：审计字段不许撒谎，边界不许静默](../bug-fix/2026-09-18-option-pricing-audit-fields-must-not-lie.md)
- 行情失败可见：[行情空了必须报出来，不许静默产出空结果](../bug-fix/2026-09-18-market-data-failure-must-be-visible.md)
- 离线端到端自检：[自检里加一条离线端到端（合成链留一）](../testing/2026-09-18-offline-end-to-end-synthetic-loo.md)

## Alternatives considered

- **拆成包 `IB/option_pricing/{bs,smile,term,live}.py`** —— 最强理由是职责分离，
  单测能按文件定位，未来换掉某个环节不用动整份文件。未选：调用方为了「一次定价」
  要跨四个模块理解依赖，公开面反而更大；这里是研究脚本环境而不是对外发布的库，
  单文件按节组织已经足够定位。
- **以 IB 服务端 `calculateOptionPrice` 为唯一引擎** —— 最强理由是与 TWS 界面上的
  数字一致，且带上 IB 自己的股息与利率口径，不用我们自己维护 `q`。未选：它与会话、
  补丁（req 54/55 的 `count` 字段）强耦合，行情被挡住就完全算不了；本地实现是唯一
  能离线自检、能在 CI 里跑的那条路。
- **以本机 Black-Scholes 为唯一引擎**（用户原本的设想是「本地与 IB 一模一样就用本地」）
  —— 最强理由是给定 IV 它是精确的、可单测、无网络依赖。未选：实测两者做不到一模一样。
  RTX 20261016 200C 那张快照里 IB 比本地（同 IV、同 r/q）高 0.14958（−5.2%），反解出 IB 的
  等效 `r − q = 0.046288`（≈4.63%），而模块用的是 0.01700，且 IB 回的 `pvDividend=None`；
  差价的主因是 IB 用它自己的 r/q，不是舍入。细节与待拍板的默认值见
  [IB 引擎自带一套 r/q，默认引擎返回的价格偏离市场](../../proposed/architecture/2026-09-18-ib-engine-own-r-q-assumptions.md)。
- **沿用三个旧模块、只新增公共实现** —— 最强理由是零风险，不需要改调用方。
  未选：用户明确要求清理，且两套实现一定会继续漂移；实际处置见
  [删除三份被取代的定价模块](../simplification/2026-09-18-delete-superseded-option-pricing-modules.md)。

## Consequences

- **收益**：定价数学、取数、口径都只有一处，改口径不必再同步五个副本；调用方一行拿到
  价格**和**来源，两个 notebook 退化成薄调用者（QQQ 11 个 cell、RTX 12 个 cell）。
- **代价与已知上限**：单文件已经很长，定位靠节号与函数名；`engine="auto"` 比纯本地多一次
  IB 往返。期限结构仍是外生假设，无法用市场数据实测它 —— 模块只保证给出显式参数与
  无套利许可区间。
- **重访触发**：公开面需要版本化（被别的服务 import）时就该拆成包；`q`（股息率）靠
  `KNOWN_DIVIDEND_YIELD` 近似值的问题已经成立 —— 那张表比 IB 的 tick 456 高 1.25~2.9 倍，处置见
  [股息率表全错，q 该取自 IB 的股息排程](../../proposed/architecture/2026-09-18-dividend-assumptions-from-ib.md)。

## Verification

- `python option_pricing.py --selfcheck` —— 36 条检查项全绿（普通与 `python -O` 都跑），
  含离线端到端、carry、parity 与美式定价各项。
- `python option_pricing.py <SYMBOL> <YYYYMMDD> <K> C`（任取一个未到期合约）—— 走实时路径，
  打印价格、IV、希腊字母、建议挂单与 `provenance`。
- `IB/qqq_algorithm_validation.ipynb`、`IB/rtx_option_pricing.ipynb` 只 import 本模块，
  自身不含任何 BS 或 IV 反解实现。
