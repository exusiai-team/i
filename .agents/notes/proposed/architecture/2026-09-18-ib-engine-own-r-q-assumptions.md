# Agent Note: IB 引擎自带一套 r/q，默认引擎返回的价格偏离市场

Status: proposed

## Problem

模块默认 `engine="auto"`：`Quote.price` 取自 IB 的 `calculateOptionPrice`，而
`Quote.delta/gamma/vega/theta` 取自本地 BS。2026-09-17 15:25 EDT 的实盘快照证明这两者用的
r/q 口径不同，差价远大于 [期权定价收敛为一个模块、一个入口](../../implemented/architecture/2026-09-18-option-pricing-single-module.md)
里原来估计的 0.01~0.04。下面的表是默认路径（`align="own"`，本地用我们自己的 r/q）上的现象。

RTX 20261016 200C：spot=193.25（last），T=0.07952 年，r=0.042，q=0.025，
目标自身盘口 2.59/2.83（mid 2.71，rel_spread 8.9%），从 mid 反解 IV=0.24173。

| 输出 | 值 |
| --- | --- |
| 引擎取 IB：`Quote.price` | 2.85958 |
| 本地 BS（同 IV、同 r/q）：`price_local` | 2.71000（= 目标自身 mid —— IV 就是从它反解的） |
| `Quote.engine_gap`（本地 − IB） | −0.14958（−5.2%） |
| CLI 据此给的「建议挂单」 | 2.80 / 2.92，而市场是 2.59 / 2.83 |
| IB 回复的 `pvDividend` | None |
| IB 希腊字母 | delta 0.33800、vega 0.19988/点（=19.99 每 1.00 vol）、theta −0.09073 |
| 返回给调用方的希腊字母（本地口径） | delta 0.32579、vega 19.61 每 1.00 vol、theta −0.08428 |

把本地模型当函数反解：要让本地价等于 IB 的 2.85958，必须让 `r − q = 0.04629`，
而我们用的是 0.01700。只把 q 当 0（`r − q = 0.042`）解释不了全部，仍差 −0.02227。
结论：约 5% 的价差里 **4.34% 是我们的 q 用错了** —— RTX 在
20261016 之前没有除息日（IB tick 456 的 `nextDate=2026-11-20`），那个期限上正确的 q 是 0
而不是表里的 2.5%；只有 0.51% 才是 IB 的口径（它的利率比我们的 4.2% 高约 0.29 个点）。
分解过程见 [股息率表全错，q 该取自 IB 的股息排程](2026-09-18-dividend-assumptions-from-ib.md)。

对派息标的，默认返回的「理想价格」比市场中间价高 5%，而这个价格是要拿去挂单的。
同时返回的希腊字母来自另一套口径：用它给 2.85958 的仓位对冲，delta 差 1.2 个点。

## Proposal

已落地的部分：`price_option(align="ib")` 会反解 IB 的等效 carry，在 IB 的 carry 下重算本地
价与希腊字母，对齐前的差记在 `engine_gap_before_align`
（见 [本地定价对齐 IB 的 carry，回测只回放快照](../../implemented/feature/2026-09-18-align-local-pricing-to-ib.md)）；
`ib_assumptions` 也只在这条路径上写出（`IB/option_pricing.py` 约 2427 行）。默认的 `align="own"`
路径没有这些，仍会静默给出偏离市场的挂单价。还剩两件事，第 1 条是纯加固，第 2 条要动默认值：

1. **把口径差摊到看得见的地方，不限于 `align="ib"`。** 默认路径的 provenance 也写
   `ib_assumptions`：IB 的等效 `r − q`、我们的 `r − q`、两者之差，以及 `pvDividend is None`
   这个事实。`|gap|` 超过价格的 1% 时，`provenance["engine_warning"]` 与 CLI 都要打印告警与
   「建议挂单可能偏离市场」的提示。目前没有 `engine_warning`，CLI 也没有 1% 告警。
2. **分支 1（目标自身有可信 IV）的默认值重新定性。** 该分支下 `price_local` 恒等于目标
   自身 mid —— IV 是从那个 mid 用我们的 r/q 反解出来的，本地价只是把它算回去。所以
   「这里返回 IB 的模型价」是个可议的选择。建议默认改成 `engine="local"`（返回与 IV 同源的价格），
   `engine="auto"` 保留双算 + 告警。**这一条推翻此前「优先 IB」（Q3）的决定，需要用户拍板，
   这也是本篇仍是 proposed 的原因。**

## Alternatives considered

- **`engine="ib"` 时把 `Quote` 的希腊字母换成 IB 的，本地那份放进 `greeks_local`** —— 最强理由：
  价格与希腊字母同源，消掉「价格来自 A、希腊字母来自 B」的混合审计。未选（本提案原先的第 1
  条，已被取代）：`align="ib"` 用 IB 的等效 carry 重算本地价与希腊字母，两者天然同口径，
  还保持了「`Quote` 的希腊字母是本地 BS」这一条不变，也避免了 IB vega「每点」到「每 1.00 vol」
  的换算风险；IB 原样返回的一组仍保留在 `provenance["ib_greeks"]`（约 2371 行）供对照。
  见 [本地定价对齐 IB 的 carry，回测只回放快照](../../implemented/feature/2026-09-18-align-local-pricing-to-ib.md)。
- **把我们的股息与利率传进 IB 的 `calculateOptionPrice`** —— 最强理由：一次性消除口径差，
  让 IB 继续当权威，且不用改默认值。未选：`ib_async` 的签名是
  `calculateOptionPrice(contract, volatility, underPrice, optPrcOptions)`，没有股息/利率参数
  （tag 456 `dividends` 是 `reqMktData` 的 genericTick，不属于这个请求），回复里的
  `pvDividend` 又是 None —— 这个口径在客户端不可控，所以只能靠文档与告警。
- **保持现状，只把 gap 写进 provenance** —— 最强理由：零行为变更，不碰用户已经拍板的
  「IB 权威」。未选：provenance 默认没人读，而 2.80/2.92 这种挂单价会被照抄。
- **分支 1 直接返回目标自身 mid 当理想价格** —— 最强理由：流动性好的合约上 mid 就是市场共识，
  比任何模型价都准。未选：对薄合约 mid 恰恰是「过时且很宽」的报价，那正是本项目要替代的东西，
  所以它只能作为分支 1 的处理，不能当全局默认。
- **双引擎取平均，或取更接近 mid 的那个** —— 最强理由：看起来最稳。未选：两个引擎的差是
  口径差（可解释、有方向），不是噪声（可平均）；取平均既不消除偏差也没有依据。

## Acceptance criteria

- 对 RTX 20261016 200C 这类派息标的，默认路径的 `provenance` 也能直接读出价差原因
  （IB 等效 `r − q` 与我们的 `r − q`），不要求先打开 `align="ib"`。
- `|gap|` 超过价格 1% 时 CLI 与 notebook 都会打印告警，不再静默给出偏离市场的挂单价。
- 默认值若改动，`selfcheck` 与两个 notebook 的既有输出同批更新；`engine="auto"` 仍能拿到
  IB 的数字做交叉校验。

## Risks

- 默认引擎改成 local 后，不在 `KNOWN_DIVIDEND_YIELD` 表里的标的会静默取 q=0 —— 同样是假设。
  告警机制必须把「q 是猜的」这件事也覆盖进去，否则偏差只是从一个看不见的地方挪到另一个。