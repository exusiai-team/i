# Agent Note: 跳出 B4 框架：周末波动溢价价差（卖 IWM / 买 SPY、QQQ）与方向盘点（否决）

Status: rejected — 用同到期的 SPY/QQQ put 对冲 IWM 周末 put 价差，任何对冲比例都让每周 Sharpe 下降（0.78 → 0.66 以下），最差周末只从 −21.9% 改善到 −17.7%；在现有 EOD 数据上，没有找到比 B4 引擎更好的框架

## Problem

用户允许跳出 B4 的框架重新设计：要么年化与回撤都比 B4 好，要么 Calmar 大幅上升；只用真实数据。

前几轮已经说明：给 B4 加叠加层、做分散，都换不来稳健的增益，见[多收益源第一轮](../../implemented/testing/2026-09-30-multi-engine-round1-harness-and-results.md)、[叠加层](2026-09-30-b4-overlays-delta-hedge-and-midweek-sleeve.md)、[空闲日条件流](2026-09-30-b4-idle-day-conditional-streams.md)。

从第一性原理出发，有两个数据事实指向一个新结构：

1. 周末方差溢价在不同标的上差别很大：周五到周一的隐含 / 实现方差比，IWM 1.76、SPY 1.54、QQQ 1.33（[广泛性检验](../../implemented/feature/2026-09-28-weekday-spread-generality-and-alpha-ledger.md)）。
2. B4 的回撤来自 2–3% 的跳空，而以前试过的对冲（17–25 天、价外 7–10% 的 IWM put）只在崩盘时赔付，买的又是最贵的 put。

## Proposal

**N1：周末波动溢价价差**。周五收盘卖 IWM 周一到期的 put 价差（0.20Δ / 4% 宽，即 B4 的核心结构），同时买**同一到期、delta 相近**的 SPY 或 QQQ put。

- 对冲腿付的溢价更少（这两个标的的 put 定价没有 IWM 那么贵），而且恰好在 B4 回撤那种 2–3% 的联合跳空里赔付。
- 名义匹配：每组 IWM 价差配 h × IWM 价 / 对冲标的价 张对冲 put。
- 筛选网格：h ∈ {0, 0.25, 0.5, 1}；对冲 put 取 |Δ| 0.20 / 0.30；对冲标的 QQQ / SPY；slip 0.5 / 1.0。
- 周五门槛与 B4 相同：VIX ≤ 30、VIX/VIX3M < 1、只做正常周末。
- 数据只读 `opt/_enriched/*_dte50.parquet` 的真实 EOD 盘口，买卖都带滑点和佣金，到期按真实收盘价结算。
- 代码：`IB2/sellput/explore/multi_engine_research/n1_screen.py`（`python n1_screen.py` 生成交易并分析，产物 `out/n1_trades_<slip>.pkl`）。
- 预设门槛：先看每周收益 / 标准差；只有对冲能在不降低 Sharpe 的前提下改善最差周末，才进入账户测试。

## 结果（slip 0.5；slip 1.0 同形，只整体低约 0.1pp）

每周收益以（价差最大亏损 + 对冲权利金）为分母：

| 对冲 | h | 每周均值 | 标准差 | 最差周 | 最差 3 周均值 | 每周 Sharpe |
|---|---:|---:|---:|---:|---:|---:|
| 不对冲（IWM 0.20Δ / 4%） | 0 | +2.59% | 3.31% | −21.9% | −16.0% | **0.78** |
| SPY 0.20Δ | 0.25 / 0.5 / 1 | +2.08 / +1.57 / +0.58% | 3.07 / 2.96 / 3.15% | −19.2 / −17.7 / −18.3% | −15.4 / −14.8 / −13.7% | 0.68 / 0.53 / 0.18 |
| SPY 0.30Δ | 0.25 / 0.5 / 1 | +1.88 / +1.18 / −0.18% | 2.85 / 2.76 / 3.63% | −17.5 / −18.0 / −18.9% | −14.6 / −13.3 / −12.1% | 0.66 / 0.43 / −0.05 |
| QQQ 0.20Δ | 0.25 / 0.5 / 1 | +1.91 / +1.35 / +0.25% | 3.35 / 3.71 / 5.35% | −19.2 / −17.8 / −18.6% | −15.6 / −15.2 / −14.6% | 0.57 / 0.36 / 0.05 |
| QQQ 0.30Δ | 0.25 / 0.5 / 1 | +1.64 / +0.82 / −0.74% | 3.32 / 4.07 / 6.77% | −17.8 / −18.6 / −20.1% | −14.8 / −13.8 / −15.9% | 0.50 / 0.20 / −0.11 |

- 对冲把均值降得远比尾部多。IWM 最差的几个周末主要是 IWM 自己跌得比 SPY、QQQ 多，对冲腿只赔回一小部分。而每个上涨周末，对冲腿都全额损失权利金，相当于放弃了周末的漂移。
- 筛选门槛就没过，不进入账户测试。
- 副产品：不对冲的 IWM 周五到周一价差（160 个周五中有 144 个过门槛），每周 +2.6% / 风险、每周 Sharpe 0.78。这就是 B4 的主引擎，在真实盘口上再次核实。

## Alternatives considered

本表是跳出 B4 框架各方向的唯一盘点（含没有跑、只列出来防止重提的方向），逐一对照已有证据，只有 N1 是新的：

| 方向 | 结论 | 依据 |
|---|---|---|
| 用 M3 急跌、M1 趋势、当日涨跌、跳空等信号给 B4 开仓加门槛或倾斜 | 因素倾斜已否决，未另跑 | [B4 周五→周二](../../implemented/feature/2026-09-29-b4-iwm-fri2-leftover-budget.md)、[B3](../../implemented/feature/2026-09-29-b3-book-tail-budget.md) |
| 比率价差 | 加深尾部，过不了尾部支配检验，未跑 | 同上 |
| 卖 call / 铁鹰 / 跨式（收集对称的方差溢价） | 约 800 个 call 格子，均值约为 0；样本期上涨，卖 call 输漂移 | [FOMC 规则与档位倍数](../../implemented/feature/2026-09-28-weekday-spread-fomc-and-sizing.md) |
| 非权益标的周末（GLD、TLT、SLV、XLE、EEM） | IS 里 14 个“稳健”格子，REP 全部为负 | 同上 |
| QQQ、SPY 宽 4% 周末流 | 已否决 | [B4 周五→周二](../../implemented/feature/2026-09-29-b4-iwm-fri2-leftover-budget.md) |
| 个股 / 杠杆 ETF 周末（NVDA、TSLA、TQQQ、SOXL） | 个股周末没有波动折扣；没有周一到期 | [周末 put spread](../../implemented/feature/2026-09-26-weekend-put-spread-iwm.md) |
| SPXW 指数期权 | $25k–$100k 整数张下回撤 −39% 至 −41% | [IWM/SPY 按星期几](../../implemented/feature/2026-09-28-iwm-spy-weekday-put-spread-tiers.md) |
| 日历、对角、VIX 期权、财报 IV 挤压 | 均已否决 | 同上、[C 中间档](../../implemented/feature/2026-09-28-weekday-spread-weekend-heavy-tier-c.md) |
| 按效率联合重配各流、MILP 分配 | 只在样本内有增益，REP 崩；回撤加深 | FOMC 笔记、[B7](../../implemented/testing/2026-09-29-b7-ledger-audit-and-frontier-retest.md) |
| 跨资产趋势、ETF 配对、短周期回归、条件买波动 | 第一轮全部不过 | [第一轮](../../implemented/testing/2026-09-30-multi-engine-round1-harness-and-results.md) |
| delta 对冲、周中分时仓、空闲日条件流 | 放弃漂移收益，或增益来自单一事件 | [叠加层](2026-09-30-b4-overlays-delta-hedge-and-midweek-sleeve.md)、[空闲日条件流](2026-09-30-b4-idle-day-conditional-streams.md) |
| 用 T-bill / 短债 ETF 放闲置现金 | 双方都能拿到，不算新 alpha，未跑 | [第一轮](../../implemented/testing/2026-09-30-multi-engine-round1-harness-and-results.md) |
| 新周末标的 IBIT、RUTW | 都不如 IWM | [新周末标的](2026-09-30-new-weekend-underlyings-ibit-rutw.md) |
| 股指期货期权的周末流（周日晚开盘即可平仓或对冲） | 本地没有期货期权和盘中数据，未跑 | — |
| 盘中（15:50 / 周一开盘）出入场 | 缺 IWM/SPY 期权盘中报价，未跑 | [盘中提案](../../proposed/testing/2026-09-26-sell-put-intraday-quote-backtest.md) |
| **N1 跨标的同到期对冲** | 本篇：Sharpe 单调下降 | 上表 |

## Risks

- **为什么在现有数据上找不到更好的框架**：
  - 这些数据里最强的收益源是 IWM 的周末 / 周一方差溢价，加上样本期偏强的周初漂移。B4 已经在尾部上限内把它加到了很高的杠杆。
  - 其他收益源（月末、急跌、其他标的）每单位尾部风险的收益都比它低一个数量级。
  - 任何对冲都同时放弃漂移。按开仓 delta 的线性归因，漂移约占 B4 收益的一半；这个归因高估了漂移，去漂移的 bootstrap 只让年化中位从 272% 降到 241%，见 [R1 稳健性体检](../../implemented/testing/2026-10-05-r1-robustness-audit-neighbourhood-score.md)。
  - 所以在“同一样本上年化与回撤都胜过 B4”这个标准下，新框架要么输给 B4，要么只是换一种方式多承担尾部风险（比如 B4X）。
- **什么情况下可以重开**：
  1. **盘中数据**：可以在周五 15:50 或周一开盘前管理周末仓。B4 回撤的根源是无法在跳空前后调整，这是唯一可能削掉全部三段回撤的新信息。
  2. **新的周末标的**：有周一到期、且方差溢价比接近 IWM 的品种。RUTW 与 IBIT 已检验，都不如 IWM，见[新周末标的](2026-09-30-new-weekend-underlyings-ibit-rutw.md)。
  3. **前瞻样本**：显示周末漂移回到长期水平。那时对冲类结构（X2、N1）才会在同一段时间上显出相对优势。
- **复现**：在 `IB2/sellput/explore/multi_engine_research/` 下运行 `PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B n1_screen.py`。
- 2026-10-08 按唯一口径 U 重测：IWM 周末腿加同到期 SPY / QQQ put 后每周 Sharpe 只降不升（0.85 → 0.73 到 0.05），账户层 12 个配置对 B4 / B4X / B4G / B4XG 全部 0/6，维持否决（[试错表 U 重测](../../implemented/testing/2026-10-08-u-retest-trial-table.md)）。
