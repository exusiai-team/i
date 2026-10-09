# IB2 期权卖方策略：sell put / put spread

卖价外 put 或 put credit spread 收权利金。多数时候小赚，少数时候大亏，收益分布是负偏的。

本文只写每个策略的**设定、规则和结果**。推导过程、试错、否掉的方案、旧口径的数字和复现命令都在 `.agents/notes/` 的笔记里，每节末尾有链接。
只用真实期权数据（ThetaData 盘口）；合成定价和"长历史压力测试"已弃用，不作结论依据。**所有结果只按唯一口径 L 报一组数**（定义见"共同设定"）。

## 结论速览

**唯一口径 L（实盘口径，2026-10-09 起）**：2020-12-01 → 2026-09-23 整段跑一次；有分钟报价的就按实盘时点用分钟报价成交——IWM 流美东 13:30（2021-10 起），全部 SPY 流 15:50（2020-01 起），其余用收盘盘口；$25k 起、slip 0.5、整数张。
此前的口径 U（2023-06 起）、保留段、向前滚动各折、6 个条件都不再用于排名（[实盘口径 L 与准入线](../../.agents/notes/implemented/process/2026-10-09-exploration-objective-calmar-gate.md)）。

**排榜与准入**（[按杠杆分档准入](../../.agents/notes/implemented/process/2026-10-09-admission-by-leverage-tier.md)）：待选按杠杆分 ×1 / ×1.5 / ×2 三档（R / I / L / V 系的 1 / 15 / 2 后缀；新结构没有倍数时算 ×1），每档按 L 的 Calmar（年化 ÷ 最大回撤的绝对值，逐日净值）排，前两名是待选。默认档由用户在待选里指定，现为 **VS15**（2026-10-09 起，原为 R1）。
新方案对所在的档过 A 或 B 之一：**A** 年化不低、回撤不深于同档某个待选（至少一项严格更好），直接替换它；**B** Calmar ≥ 同档第二名 + 0.3（下表"B 线"），回撤比同档第一名深时，还要比把第一名实际放大到同样回撤的版本年化更高。
硬门槛（任一不过就否决）：① 同跌 12% 在场亏损超过 100% 权益；② 去掉最好的一笔或最好的一周后 A / B 不再成立；③ 同跌 3% / 12% 在场亏损比对照（A 为被替换者，B 为同档第一名）更深；④ 对对照，向前滚动 3 折连乘更低、最差一折回撤更深、保留段 Calmar 更低，或 2021–2026 年收益不低于对照的年份少于 4 年。
③ 只有在同跌 12% 不更深、回撤不更深、同跌 3% 加深的百分点不超过年化增加的百分点时才放宽，由 Claude 判定并写明"用尾部换来"。

| 档 | 名次 | 策略 | 笔数 | 年化 | 最大回撤 | Calmar | Sharpe | 最差一天 | 最差月 | 同跌 3% / 12% 在场亏损 |
|---|---|---|---|---|---|---|---|---|---|---|
| ×1 | 1 | **VS1**（二.5，待选） | 508 | 41.4% | −8.9% | **4.66** | 2.77 | −8.8% | −3.5% | −21% / −35% |
| ×1 | 2 | **V1**（二.5，待选） | 465 | 37.8% | −9.2% | **4.12**（B 线 4.42） | 2.49 | −9.1% | −3.2% | −20% / −35% |
| ×1 | 3 | L1（二.5） | 484 | 39.0% | −12.8% | 3.04 | 2.50 | −8.5% | −5.1% | −20% / −35% |
| ×1 | 4 | E1（二.5） | 1610 | 30.1% | −10.2% | 2.93 | 2.32 | −10.2% | −5.2% | −17% / −35% |
| ×1 | 5 | R1 稳健，原默认（二.5） | 558 | 31.1% | −12.6% | 2.47 | 2.27 | −12.3% | −8.0% | −17% / −35% |
| ×1 | 6 | I1（二.5） | 460 | 34.0% | −15.1% | 2.25 | 2.18 | −12.1% | −7.0% | −20% / −35% |
| ×1.5 | 1 | **VSC15**（二.5，待选；未过 ③④，用户破例） | 625 | 71.3% | −11.8% | **6.02** | 2.95 | −10.6% | −3.5% | −31% / −50% |
| ×1.5 | 2 | **VS15**（二.5，待选，默认） | 629 | 68.7% | −11.9% | **5.79**（B 线 6.09） | 2.94 | −11.0% | −3.6% | −25% / −50% |
| ×1.5 | 3 | V15（二.5） | 582 | 61.5% | −12.7% | 4.85 | 2.63 | −10.3% | −5.8% | −29% / −50% |
| ×1.5 | 4 | L15（二.5） | 565 | 60.8% | −15.0% | 4.06 | 2.55 | −12.4% | −5.8% | −29% / −50% |
| ×1.5 | 5 | R15 进取（二.5） | 533 | 47.5% | −17.8% | 2.67 | 2.23 | −17.4% | −11.6% | −25% / −50% |
| ×1.5 | 6 | I15（二.5） | 487 | 51.4% | −22.3% | 2.31 | 2.14 | −17.4% | −10.6% | −29% / −50% |
| ×2 | 1 | **VC2**（二.5，待选；未过 ③④，用户破例） | 619 | 95.1% | −17.4% | **5.47** | 2.58 | −16.4% | −7.1% | −49% / −65% |
| ×2 | 2 | **V2**（二.5，待选） | 626 | 85.9% | −17.5% | **4.90**（B 线 5.20） | 2.61 | −14.8% | −7.1% | −38% / −65% |
| ×2 | 3 | L2（二.5） | 641 | 88.4% | −25.1% | 3.52 | 2.58 | −14.9% | −9.1% | −38% / −65% |
| ×2 | 4 | R2 放大（二.5） | 548 | 64.0% | −20.9% | 3.06 | 2.31 | −18.2% | −10.6% | −32% / −65% |
| ×2 | 5 | I2（二.5） | 566 | 72.6% | −25.9% | 2.80 | 2.29 | −18.0% | −9.1% | −38% / −65% |
| 不分档 | | 计划 C（二.3） | 370 | 52.3% | −26.9% | 1.94 | 2.07 | −23.5% | −19.9% | −21% / −72% |
| 不分档 | | B4G（二.5，旧进取档） | 1391 | 106.2% | −61.1% | 1.74 | 1.90 | −44.3% | −45.5% | −43% / −86% |
| 不分档 | | B4XG（二.5，旧放大档） | 1430 | 120.8% | −69.9% | 1.73 | 1.88 | −48.4% | −49.6% | −53% / −95% |
| 不分档 | | C80G（二.5，旧稳健档） | 746 | 59.5% | −44.7% | 1.33 | 1.74 | −30.9% | −29.8% | −33% / −58% |
| 不分档 | | SOXL C + W1（二.4） | 215 | 57.0% | −43.5% | 1.31 | 1.35 | −28.4% | −15.1% | 在场风险峰值 83%，跌破长腿亏满 |
| 不分档 | | SOXL `spread.FINAL`（二.2） | 111 | 22.3% | −26.9% | 0.83 | 0.99 | −12.5% | −9.5% | 在场风险峰值 47%，跌破长腿亏满 |

IWM / SPY 组合的数字来自 `explore/intraday/out/s15_lbasis_L.csv` 与 `s15_tail_L.csv`（`U_EXEC=L intraday/s15_lbasis.py`：IWM 13:30 用 `s12_resel` 的成交表，全部 SPY 流 15:50 用 `l_spy1550` 的成交表）；
不设 `U_EXEC` 时同一脚本的 `eod` 行（SPY 全用收盘盘口）逐位等于此前的 `ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade_i1330_eval.csv`。
同跌一列是周五 / 周一 / 周四开仓后在场仓位的到期内在价值占权益的最坏值（IWM、SPY 同跌，不计已收权利金）。SOXL 两行来自 `explore/spread/l_long_summary.csv`（`l_long.py`，见二.2）。

- VSC15 / VC2 = VS15 / V2 不变，只在 20 日已实现波动低于 τ 时把小跌情景（同跌 ≤ 4.7% / ≤ 8%）的尾部上限放宽到最多 1.25 / 1.5 倍。同杠杆对 VS15 / V2：年化 71.3% 对 68.7%、95.1% 对 85.9%，回撤几乎相同，保留段 134.1% / −9.7% 对 115.8% / −13.0%；
  代价：同跌 3% 在场亏损 −31% / −49%（VS15 / V2 −25% / −38%）；没过事先定的进步标准（VSC15 向前滚动最差一折深 0.4pp、VC2 保留段 Calmar 低 0.11），用户决定仍收（见二.5）。
- VS 系（VS1 / VS15）= 选档多一个 SPY 周五→周二开仓位后重选，再叠 V 系定仓。同杠杆对 V 系：VS15 年化 68.7% 对 61.5%、回撤 −11.9% 对 −12.7%，向前滚动连乘 ×3.79 对 ×3.31；
  代价：领先几乎全在 2023（2024 起 SPY 周五→周二很少开得出），保留段 VS15 115.8% / −13.0% 不如 V15 131.5% / −9.3%（见二.5）。
- V 系（V1 / V15 / V2）= L 系的比例不变，当天新单按波动反向定仓（前一交易日 IWM、SPY 20 日已实现波动越高仓越小，倍数 0.5–1.5）。同杠杆对 L 系：V15 年化 61.5% 对 60.8%、回撤 −12.7% 对 −15.0%，向前滚动与保留段也更好（见二.5）。
- L 系（L1 / L15 / L2）= R 系的同一选法，改在完整 L 执行（IWM 13:30 + 全部 SPY 流 15:50）上重选；E1 = R、I、L 三种选法各折选择的平均。L15 比 R15 年化高 13pp、回撤浅 2.8pp，L1 的最差一天 −8.5%（R1 −12.3%），E1 回撤最浅（−10.2%）。
  代价：比例大半在 L 全段上选，领先主要来自 2024-10 → 2025-09；保留段（2025-09-25 起）L 系年化更高但回撤比 R 系深 4–6pp；L1 在 2021–2022 几乎不赚（见二.5）。
- SPY 流改按 15:50 盘中成交后，R、I 系年化少 4–8pp、回撤深 4–6pp（R1 35.3% / −8.5% → 31.1% / −12.6%，Calmar 4.14 → 2.47）：几笔开仓次日收盘的亏损在盘中报价下刚过 2 倍权利金、触发停损，EOD 盘口下没触发、之后回到止盈（S14）。
  I 系的 SPY 周五→下周五、旧档的 SPY 流也一并换成 15:50 后，I15 / I2 降到 2.31 / 2.80，旧档降到 1.33–1.74。
- 三个 R 档是同一组结构的三个杠杆，Calmar 2.5–3.1，杠杆越大越高；再往上加，分级尾部上限把仓位卡住，年化不再升。I15 / I2 = I1 × 1.5 / 2（`strategy.TIERS`）。
- 旧档（C80G / B4G / B4XG / 计划 C）重押 IWM 周五→周一窄价差，L 上的回撤主要来自 2021–2022（最深一天 2022-06-13，周末 IWM −4.7%）。

**读榜要知道的偏差**：
- R、I、L、E 系的比例是在 2020-12 → 2025-09 上选的，L 全段大半是它们的训练期，Calmar 偏乐观；旧档在 2023-06 起选，2020-12 → 2023-05 对它们是样本外。
- 回撤基本是单日跳空（R1 最大回撤 −12.6%，最差一天 −12.3%），真实风险看同跌一列。1990 年以来会开仓的窗口里最坏的真实联合跌幅是 1997-10 那个周末（IWM −6.1%）。
- 样本期 IWM 周末漂移（+0.225%）远高于 2000–2023（+0.005%）；漂移回到常态，年化会降，尾部不会降（[R1 稳健性体检](../../.agents/notes/implemented/testing/2026-10-05-r1-robustness-audit-neighbourhood-score.md)）。
- SPY 2021-12 前、SOXL 全段没有分钟报价，用收盘盘口代替 15:50；Value 没有成交数据，限价单能否成交只能按 NBBO 推断；盘后大跌把价外短腿推进价内的行权没有模拟（[真实表现体检](../../.agents/notes/implemented/testing/2026-10-05-real-performance-audit-tails-expiry-cost.md)）。
- 闲置现金按 IBKR 规则计息可叠加在任一档上，L 不算（[闲置现金利息](../../.agents/notes/implemented/testing/2026-10-08-u3-idle-cash-interest.md)）。
- 各档的在场风险峰值在 44%–100% 之间，共用一个账户的风险预算，不能在同一个 $25k 账户里同时满额做两档。

## 共同设定（唯一口径 L）

| 项 | 设定 |
|---|---|
| 窗口 | 2020-12-01 → 数据最后一天（当前 2026-09-23），整段一次跑完，不分段、不另报条件。标的在窗口起点没有真实期权数据的策略不上榜 |
| 期权数据 | 只用 ThetaData 真实盘口：Value 期权 EOD 2020-01 起（`data/extra/theta/raw`，HF bucket `silverwolf-x/i` 的 `extra/`；`THETADATA_TIER=value` 时读取层自动把起点放到 2020，面板写到 `explore/ab_xasset/long/`，加工链写到 `explore/opt/_enriched_value/`），IWM 1 分钟 NBBO 2021-06 起，SPY 1 分钟 NBBO 2020-01 起 |
| 开仓时点 | 按策略的实盘时点，有分钟报价的日子用当时的链选腿成交：IWM 流美东 13:30（`intraday/s12_resel.py`）；全部 SPY 流 15:50，止盈流收盘止盈 30% + 收盘 2 倍停损（`intraday/l_spy1550.py`），尾部预算的基准价同日换成该分钟的平价远期。没有分钟报价的日子与流（IWM 挂牌前的 RUTW 补位、SOXL）用 17:15 ET 生成的收盘盘口 |
| 挂牌缺口 | IWM 周一 / 周三到期 2021-10、周二到期 2024-04 才挂牌，此前同参数的单用同一指数 RUTW（罗素 2000 指数周期权，现金结算）的真实 EOD 成交补位，单独成流、紧跟原流抢额度，尾部情景与 IWM 同跌，按 0.1 张取整（RUTW 一张约等于 10 张 IWM）（`ab_xasset/gapfill.py`）；RUTW 也没有就不开 |
| 门槛 | 用开仓时刻已知的值：13:30 开仓时，此刻或前一交易日收盘的 VIX、VIX3M 任一通过；FOMC 用完整日历（`strategy.FOMC_PAST` + 现行日历） |
| 标的与 VIX 日线 | IB、ThetaData 股票 EOD、yfinance |
| 成交 | 限价 = 中间价往对手方让半个价差的一半（slip 0.5）；收盘查止盈与停损；佣金 $0.65/张/腿/次，持有到期不收佣金 |
| 到期 | 按 IBKR 规则：两腿都价外任其作废；两腿都价内任其自动行权、被行权，股票对冲，IBKR 行权 / 被行权 $0 佣金；美东 15:50–15:55 现价在两行权价之间或离短腿 < 0.25%（`strategy.EXPIRY_BAND`）时，收盘前只买回短腿，长腿任其作废。各档张数远超账户能承接的行权股票，不平就会被 IBKR 按到期后保证金不足强平。买回短腿按当时盘口（mid + slip × 半价差）+ $0.65 计入净值（`ab_xasset/expiry_rule.py` 的 MIN_0.25%）；RUTW 补位单现金结算，零成本 |
| 账户 | $25,000 起，整数张数；单笔最大亏损 = 比例 × 当前权益，在场最大亏损合计设上限；不算闲置现金利息 |
| 指标 | 年化、最大回撤（逐日净值）、Calmar、Sharpe（逐日净值，rf = 0、一年 252 天，没有持仓的交易日记 0 收益）、最差一天、最差月 |
| 尾部 | 只报到期损益公式和标的真实跌幅次数，两者分开报告，不合成净值；同跌 12% 在场亏损超过 100% 一票否决 |
| 不模拟 | 提前行权；盘后大跌把价外短腿推进价内后的行权（2023 年起的样本里只有 2025-04-02 一次，约 −5% 到 −8% 权益） |

2026-10-09 前用的是口径 U：2023-06-01 → 2026-09-23、EOD 收盘开仓、6 个条件、P0 / DEV / REP 分段（`explore/ab_xasset/unified.py`）。U 的补位、到期、成交规则沿用到 L；U 下的数字留在各笔记里作历史，不用于排名
（[唯一口径 U](../../.agents/notes/implemented/testing/2026-10-08-unified-basis-and-entry-selection.md)、[试错表 U 重测](../../.agents/notes/implemented/testing/2026-10-08-u-retest-trial-table.md)）。佣金与到期费用的核对见[第二轮研究与费用对齐](../../.agents/notes/implemented/testing/2026-09-29-payoff-shapes-credit-information-round2.md)。

数据布局与下载见 [`IB2/AGENTS.md`](../AGENTS.md) 和[下载器笔记](../../.agents/notes/implemented/process/2026-09-29-thetadata-free-serial-pipeline.md)。

## 策略

### 1. 老K CSP 验证：SOXL / QQQ / SOXX 周期权

> 逐笔验证（市价成交、单笔统计），不是账户回测，不上榜。

**设定**（富途"老K"的做法；`margin.py`、`options.py`）：IV ≥ 100% 时卖 SOXL 周期权 put，行权价在现价下方 25%–30%；赚 80% 止盈；周三 / 四 / 五错开开仓。宣称年化约 25%。

**结论**：
- 只做 SOXL；QQQ / SOXX 的远价外窄 spread 不可行（盘口太宽、佣金占权利金 5%–70%，按 IBKR 规则买回短腿后每笔为负）。要做 spread 按二.2。
- 做 CSP 时：3–5 个交易日价外 ≥ 25%，6–9 个交易日价外 ≥ 30%；20 日已实现波动率处在最高 1/5 时放到价外 30% 以上或不开；限价挂在中间价附近；按"某一周跌 40%"定仓位；保留 80% 止盈。

推导与逐笔数字：[安全边际研究](../../.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md)。

### 2. SOXL put credit spread：`spread.FINAL`

**设定**（`spread.py`，`spread_SOXL.ipynb`）：
- 开仓：收盘 VRP = iv_atm − rv20 ≥ 0.15。iv_atm 是约 7 天到期的平值 put IV，rv20 是 20 日已实现波动率。
- 到期：离 21 天最近（18–25 天）。
- 短腿 |Δ| ≈ 0.30，当日成交量 ≥ 200，相对价差 ≤ 20%；长腿 |Δ| ≈ 0.10，成交量 ≥ 50。
- 赚 70% 止盈，否则持有到期；不止损。
- 仓位：单笔最大亏损 ≤ 权益 8%，在场合计 ≤ 40%。

**L 结果**（`explore/spread/l_long.py`，榜上第 23）：111 笔、胜率 91.9%，22.3% / −26.9%，Calmar 0.83，Sharpe 0.99；最差一天 −12.5%（2022-10-14），最差月 −9.5%，在场风险峰值 47%。

| 2020-12 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 至 9 月 |
|---|---|---|---|---|---|---|
| 0.0% | +2.6% | +7.5% | +44.1% | +21.3% | +33.4% | +25.0% |

- 回撤几乎全在 2022-10：SOXL 跌到 $8–9，价外 spread 被一路击穿；最差三天 2022-10-14 −12.5%、2023-10-25 −8.6%、2022-10-07 −8.2%。
- 2023-06 前样本薄：2020-12 没有开仓，2021 年只开 4 笔（低价 SOXL 的相对价差宽，过不了流动性门槛）。
- 数据：期权是 Value EOD；SOXL 股价 2023-06 前用 yfinance，15 拆 1（2021-03-02）前的价格乘 15 与行权价对齐，到期跨过拆股日的单不开。
- `spread.features` 的 iv_atm 在两个到期离 7 天一样近时取哪个不固定（1502 天里 27 天），不同取法让 L 年化相差约 0.5pp；表里用与旧 README 缓存一致的取法（`tie=readme`），代码现状（`asis`）为 110 笔、22.0%。

推导、试错与选参：[spread 账户回测](../../.agents/notes/implemented/feature/2026-09-26-soxl-put-credit-spread-account-backtest.md)、
[spread vs CSP 与定稿](../../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md)、
[按每轮 2% 加仓（否决）](../../.agents/notes/rejected/feature/2026-09-26-put-spread-size-for-2pct-per-round-compounding.md)。

### 3. IWM 周末 + 周一→周二：计划 C

> 二.5 各档的前身，对照。

**设定**（U 口径的面板：`ab_xasset/u_readme.py` 的 `PlanC`）：
- 周五收盘开 IWM 下周一到期的 spread，只做普通周末；周一收盘开周二到期。两次都只要求当天收盘 VIX ≤ 30（没有期限结构门槛）。
- 短腿 |Δ| ≈ 0.20；长腿 = 短腿行权价 − 8% × 远期价附近的一档。
- 张数 = 0.7 × 权益 / 每张最大亏损，取整（$25k 约 9 张）。持有到期，不止盈不止损。

**L 结果**：370 笔，52.3% / −26.9%，Calmar 1.94，Sharpe 2.07，最差一天 −23.5%，最差月 −19.9%（榜上第 18）。

收益来自周末：休市期间期权照样衰减，标的波动却小。推导与试错：[周末 put spread](../../.agents/notes/implemented/feature/2026-09-26-weekend-put-spread-iwm.md)。

### 4. SOXL 核心仓 + 周五快轮：C + W1

> 与 FINAL 并存的进取版，`spread.FINAL` 不变。

**设定**（`explore/soxl_timing/`）：
- 核心仓 C：每天收盘 VRP ≥ 0.10 就开。其余同 FINAL：18–25 天到期，0.30Δ / 0.10Δ，流动性门槛，止盈 70%，不止损；单笔 8%。
- 周五快轮 W1：周五收盘 VRP ≥ 0.10 时开下周五到期（节假日取那一周最后一个到期）；0.30Δ / 0.10Δ（Δ 容差 0.08），止盈 50%，否则持有到期；单笔 15%。
- 两条腿在场最大亏损合计 ≤ 权益 70%。

**L 结果**（`explore/spread/l_long.py`，榜上第 22）：215 笔、胜率 92.6%，57.0% / −43.5%，Calmar 1.31，Sharpe 1.35；最差一天 −28.4%（2022-10-14），最差月 −15.1%，在场风险峰值 83%（权益缩水后按缩水的权益算，超过 70% 上限）。

| 2020-12 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 至 9 月 |
|---|---|---|---|---|---|---|
| +2.2% | +18.1% | +13.5% | +105.3% | +44.0% | +87.9% | +78.7% |

- 2022-10-14 一天 −28.4%：一张 W1（8.5 / 7，43 张，2022-10-07 开）到期两腿都价内，亏 $5,184，其余在场的核心仓也一起亏；其次 2023-10-25 −13.0%、2022-10-11 −12.5%。
- 2023 年起的平静段（旧 README 的 76.4% / −21.7%）把 Calmar 抬到 3.5；2020-12 → 2023-06 这段只有 33.2% / −43.5%。iv_atm 取法的差别同二.2（`asis` 为 214 笔、56.5%）。

推导与试错（当周 + 下周分仓、开平仓日、平仓规则、结构、排班、仓位前沿）：[SOXL 开平仓日与周五快轮](../../.agents/notes/implemented/feature/2026-09-27-soxl-spread-entry-exit-friday-round.md)、[选参报告](explore/soxl_timing/u2_REPORT.md)。

### 5. IWM/SPY 按星期几的 put 价差组合

**共同规则**（`explore/opt/strategy.py`）：
- 一条流 = 标的 × 开仓星期几 × 到期（开仓后第 h 个交易日）× 短腿 |Δ| × 宽度（长腿 = 短腿行权价 − 宽度 × 远期价）× 出场。
- VIX ≤ 30 才开；**周五开的流另要求 VIX / VIX3M < 1**（期限结构倒挂的周五不开）。
- **持有 ≥ 2 个交易日的流，持有期内有 FOMC 决议日不开**；中间夹休市的长间隔不做。
- 单笔最大亏损 = 单笔比例 × 权益；在场最大亏损合计 ≤ 100% 权益，额度按列出的顺序先到先得。

**R 系（现行档，`strategy.TIERS["R1" / "R15" / "R2"]`）**：

| 流（额度顺序） | 开仓 → 到期 | 短腿 / 宽度 | 出场 | R1 | R15 | R2 |
|---|---|---|---|---|---|---|
| iwm_fri1_d25_w20 | 周五 → 周一 | 0.25Δ / 20% | 持有到期 | 0.39 | 0.585 | 0.78 |
| iwm_mon1_d25_w8 | 周一 → 周二 | 0.25Δ / 8% | 持有到期 | 0.43 | 0.645 | 0.86 |
| spy_thu6_d20_w16 | 周四 → 第 6 个交易日 | 0.20Δ / 16% | 止盈 30% | 0.77 | 1.0 | 1.0 |
| iwm_fri2_d20_w2 | 周五 → 周二 | 0.20Δ / 2% | 持有到期 | 0.19 | 0.285 | 0.38 |

- 停损：持有 ≥ 2 天的仓位，开仓日之后、到期前某次收盘买回成本 ≥ 3 × 权利金（亏损 ≥ 2 倍权利金）就整组平。
- 尾部上限按跌幅分级：周一、周四、周五每开一笔，16 个情景（IWM、SPY 同跌 2%–12% 与 1990 年以来 5 组真实最坏联合跌幅）下在场亏损 ≤ c × min(1, sqrt(跌幅 / 12%)) × 权益，c = 0.35 / 0.50 / 0.65（同跌 3% 只准用一半），超出就把这一笔削到刚好不超。
- 来源：2020-12 起长 EOD 上 3 折向前滚动选结构与比例（资金效率打分、扩网格、2 倍停损、分级上限），R15 / R2 = R1 × 1.5 / 2；IWM 流改在 13:30 开仓来自分钟报价检验（同 Δ 多收 5%–11% 的权利金）。

**I 系（候选，`plan.py --tier I1|I15|I2`）**：同一选法改在 13:30 盘中成交上重选。SPY 周五→下周五 Δ0.20 宽 8% 0.05、IWM 周一→周二 Δ0.25 宽 8% 0.40、IWM 周一→周三 Δ0.10 宽 8% 0.44、
SPY 周四 Δ0.20 宽 16% 0.70、IWM 周五→周二 Δ0.25 宽 2% 0.29；I15 / I2 = × 1.5 / 2，停损与尾部上限同 R 系。

**L 系与 E1（候选，`plan.py --tier L1|L15|L2|E1`）**：同一选法在完整 L 执行（IWM 13:30 + 全部 SPY 流 15:50，`intraday/l_spy1550.py`）上重选，`intraday/s16_lsel.py`。
L1：SPY 周五→下周五 Δ0.20 宽 8% 0.05、IWM 周一→周二 Δ0.25 宽 8% 0.20、IWM 周一→周三 Δ0.10 宽 8% 0.50、SPY 周四 Δ0.40 宽 16% 0.24、IWM 周五→周二 Δ0.25 宽 2% 0.26；L15 / L2 = × 1.5 / 2，停损与尾部上限同 R 系。
E1 = R、I、L 三种选法在 F1 / F2 / F3 / FINAL 的稳健选择逐流平均（16 条流，不另调比例），尾部上限同 R1。

| $25k、slip 0.5 | L 全段 | 6 个条件的 Calmar | 向前滚动 3 折连乘 / 最差一折回撤 | 保留段 2025-09-25 → 2026-09-23 |
|---|---|---|---|---|
| L1 | 39.0% / −12.8% | 2.72–3.27（R1 1.91–2.47） | ×2.19 / −12.5%（R 系选法 ×1.56 / −13.6%） | 79.9% / −11.1%（R1 58.1% / −6.7%） |
| L15 | 60.8% / −15.0% | 2.84–4.11（R15 2.04–2.67） | ×3.16 / −15.9%（×1.97 / −18.6%） | 118.4% / −14.2%（R15 98.8% / −8.6%） |
| L2 | 88.4% / −25.1% | 3.03–3.59（R2 2.41–3.06） | ×4.70 / −18.6%（×2.14 / −20.6%） | 171.3% / −17.8%（R2 133.8% / −12.9%） |
| E1 | 30.1% / −10.2% | | ×1.79 / −7.7%（全部候选里最浅） | 53.3% / −5.8% |

- L 系逐年（$25k）：L1 2021 +3.9%、2022 +1.8%、2023 +28.2%、2024 +74.4%、2025 +91.1%（R1 +20.2%、+1.9%、+25.3%、+51.9%、+44.0%）。没有周五→周一流，IWM 周一 / 周三 / 周二到期挂牌前只有 RUTW 补位，所以 2021–2022 几乎不赚；向前滚动的领先也主要在 F3（2024-10 → 2025-09）。
- L1 的 SPY 周四流一张最大亏损约 $12k，$25k 账户多数周开不出（$25k 484 笔，$1M 680 笔）；E1 的 16 条流在 $25k 下多数小比例的流开不出。
- 去掉最好一笔 / 最好一周后 Calmar 只降 0.03–0.10；同跌 12% 在场亏损等于角色上限。

**V 系（候选，`plan.py --tier V1|V15|V2`）**：L1 / L15 / L2 的比例、停损、尾部上限都不变，当天全部新单的单笔比例再乘 `strategy.vol_mult`：
clip(τ / X, 0.5, 1.5)，X = 开仓日前一交易日收盘为止 IWM 与 SPY 20 日已实现波动（对数收益、年化）的平均（`strategy.rv20`，实盘 `plan(..., rv20=...)` 要传），
τ = 0.1763（选参段 2020-12 → 2025-09 上 X 的中位数，不另调）。`intraday/s18_invvol.py`；改进轮试过的 `vix` 变体方向相反（波动越高仓越大），向前滚动变差。

| $25k、slip 0.5 | L 全段 | 6 个条件的 Calmar | 向前滚动 3 折连乘 / 最差一折回撤 | 保留段 |
|---|---|---|---|---|
| V1 | 37.8% / −9.2% | 3.20–4.12（L1 2.72–3.27） | ×2.24 / −9.5%（L1 ×2.19 / −12.5%） | 86.3% / −9.3%（L1 79.9% / −11.1%） |
| V15 | 61.5% / −12.7% | 3.37–4.85（L15 2.84–4.11） | ×3.31 / −11.8%（×3.16 / −15.9%） | 131.5% / −9.3%（118.4% / −14.2%） |
| V2 | 85.9% / −17.5% | 3.60–4.90（L2 3.03–3.59） | ×4.85 / −15.6%（×4.70 / −18.6%） | 198.9% / −10.9%（171.3% / −17.8%） |

- 机制：L 系的最大回撤是 2022-08 → 2022-10 熊市的慢跌（SPY 周四 Δ0.40 流 6 笔亏 $3.4k、IWM 周一→周三一笔亏 $1.6k），那段 20 日波动高、倍数中位 0.75（0.56–1.02）；
  倍数顶到 1.5 的只有 6% 的交易日，放大的部分又常被分级尾部上限削掉，所以年化几乎不变、回撤浅 2.3–7.6pp。同跌 3% / 12% 在场亏损与 L 系相同（尾部上限没变）。
- 向前滚动各折自己的 τ：F1、F3 回撤更浅（V15 −11.8% / −11.2% 对 −15.9% / −11.5%），F2 不变；逐年 2025 少赚（V15 +130% 对 +149%），2023、2026 多赚。
- 同一族里 VIX 版（X = 前一交易日 VIX）Calmar 4.03 / 4.80 / 4.64，向前滚动连乘低于 L 系；上限 2.0 与 1.5 差不多（V15 4.70）。只收已实现波动、上限 1.5 这一版。

**VS 系（候选，`plan.py --tier VS1|VS15`）**：选档（`U_VARIANT=wide+eff+stop2+grade+sf2 U_EXEC=L u_long_select.py r3`）比 L 系多一个开仓位：SPY 周五 → 周二到期（持有到期 + 收盘 2 倍停损），排在额度顺序最后；
VS1 = FINAL 稳健 spy_fri5_d20_w8 0.05、iwm_mon1_d25_w8 0.22、iwm_mon2_d10_w8 0.13、spy_thu6_d40_w16 0.21、iwm_fri2_d25_w2 0.26、spy_fri2_d15_w2 0.19，VS15 = × 1.5；定仓同 V 系，尾部上限同 R1 / R15。`intraday/s22_sf2.py`。

| $25k、slip 0.5 | L 全段 | 6 个条件的 Calmar | 向前滚动 3 折连乘 / 最差一折回撤 | 保留段 |
|---|---|---|---|---|
| VS1 | 41.4% / −8.9% | 3.43–4.66（V1 3.20–4.12） | ×2.59 / −9.5%（V1 ×2.24 / −9.5%） | 91.6% / −9.2%（V1 86.3% / −9.3%） |
| VS15 | 68.7% / −11.9% | 3.58–5.79（V15 3.37–4.85） | ×3.79 / −11.8%（×3.31 / −11.8%） | 115.8% / −13.0%（131.5% / −9.3%） |

- 机制：选档把 IWM 周一→周三从 0.50 降到 0.13，比例给了 SPY 周五→周二。它在 L 全段只开 55 笔，40 笔在 2023（IWM 周二到期 2024-04 才挂牌）；2024 起尾部预算先被 IWM 周五→周二占满，每年只开 2–5 笔。
- 逐年（VS15 对 V15）：2022 −2.1% 对 +2.6%、2023 +84.8% 对 +43.4%，2024–2026 相差不到 8pp。F1 训练段没有 SPY 周二到期，向前滚动 F1 与 V 系相同。
- × 2（L Calmar 4.56 < V2 4.90，保留段回撤 −16.6%）不收；不定仓的同一比例 × 1 / 1.5 / 2 为 4.30 / 4.07 / 3.88。

**VSC15 / VC2（候选，`plan.py --tier VSC15|VC2`）**：VS15 / V2 的比例、停损、定仓、尾部上限都不变，当天情景里 IWM、SPY 跌幅都 ≤ thr 的那几档上限再乘
`strategy.cap_mult` = clip(τ / X, 1, hi)（X、τ 同 V 系；只放宽、不收紧；同跌 8% 以上与真实最坏联合跌幅不动）。VSC15 = (thr 4.7%, hi 1.25)、VC2 = (8%, 1.5)，
是 `intraday/s25_capvol.py` 在选参段训练上挑的。

| $25k、slip 0.5 | L 全段 | 6 个条件的 Calmar | 向前滚动 3 折连乘 / 最差一折回撤 | 保留段（Calmar） |
|---|---|---|---|---|
| VSC15 | 71.3% / −11.8% | 3.70–6.02（VS15 3.58–5.79） | ×3.98 / −12.2%（×3.79 / −11.8%） | 134.1% / −9.7%（13.84；VS15 8.88） |
| VC2 | 95.1% / −17.4% | 3.97–5.47（V2 3.60–4.90） | ×4.85 / −15.6%（同 V2，三折训练段都挑不放宽） | 242.4% / −13.4%（18.16；V2 18.27） |

- 机制：同跌 3% 那档的上限按"任何时候都可能一个周末跌 3%"定，平静期这类跌幅少见；放宽后 IWM 周五→周二与 SPY 周五→周二在平静周多开（2026-09-18 回放：VSC15 13 张对 VS15 10 张，VC2 20 张对 V2 13 张）。
- 逐年（VSC15 对 VS15）：18.7 / −2.1 / 88.1 / 127.2 / 138.7 / 91.2%，6 年都不低；VC2 对 V2 2023 少 1.2pp，其余 5 年更高。
- 没过事先定的进步标准，用户 2026-10-09 决定仍收；代价在尾部：同跌 3% 在场亏损 −31% / −49%，同跌 12% 不变（−50% / −65%）。

**旧档（对照，`strategy.TIERS` 保留）**：

| 流 | 开仓 → 到期 | 短腿 / 宽度 | 出场 | C80G | B4G | B4XG |
|---|---|---|---|---|---|---|
| iwm_fri1 | 周五 → 周一 | 0.20Δ / 8% | 持有到期 | – | 11.97% | 13.17% |
| iwm_fri1_w4 | 周五 → 周一 | 0.20Δ / 4% | 持有到期 | 48% | 62.24% | 68.47% |
| spy_fri1_w | 周五 → 周一 | 0.40Δ / 8% | 持有到期 | – | 3.59% | 3.95% |
| spy_fri5 | 周五 → 下周五 | 0.40Δ / 2% | 止盈 30% | – | 8.38% | 9.22% |
| iwm_mon1 | 周一 → 周二 | 0.20Δ / 8% | 持有到期 | – | 1.80% | 1.98% |
| iwm_mon1_w4 | 周一 → 周二 | 0.20Δ / 4% | 持有到期 | 6% | 8.98% | 9.88% |
| iwm_mon2 | 周一 → 周三 | 0.20Δ / 2% | 持有到期 | 11.52% | 17.24% | 18.96% |
| spy_thu6 | 周四 → 第 6 个交易日 | 0.30Δ / 2% | 止盈 30% | 5.76% | 3.83% | 4.21% |
| iwm_fri2 | 周五 → 周二 | 0.20Δ / 4% | 持有到期 | – | 10%，排最后 | 11%，排最后 |
| 尾部预算 | | | | 无 | B2 的最坏账本（11 个情景） | 在场亏损 ≤ 95%（16 个情景） |

旧档的比例都在 2023-06 → 2026-09 的平静段上选的，在那段 Calmar 11–13，L 上只有 1.5–2.0。其余对照档（A / A4 / A5 / B / B2 / B3 / B4 / B4L / B4X / C / C80 / B4LG）的定义见 `strategy.py` 和下面的笔记。

**L 结果**：见结论速览的榜（IWM / SPY 各档）。

**实盘执行**（`plan.py`，一天两次，默认档 VS15，`strategy.DEFAULT_TIER`）：
- 美东 13:30 `plan(..., mode="open")`：开 IWM 流的新仓（`strategy.ENTRY_TIME`）和止盈 GTC 单。门槛用"此刻的 VIX、VIX3M 或前一交易日收盘值任一通过"，要传 `vix`、`vix3m`、`vix_prev`、`vix3m_prev`；尾部预算的 `spots` 传此刻的 IWM、SPY 价。
- 美东 15:50–15:55 `plan(..., mode="close")`：到期日处理——现价在两行权价之间或离短腿不到 0.25% 的价差只买回短腿（`close_before_expiry`），两腿都价内的任其行权对冲（`settle_at_expiry`）；
  收盘停损（`stop_close`，持仓要带开仓日 `opened`，开仓日之后、到期前买回成本 ≥ 3 × 权利金就整组平）；以及 SPY 流的新仓（SPY 分钟报价 2022-01 起，开仓越早越差，13:30 在选参段与向前滚动 3 折都输 15:50，S14）。
- 其他档用 `--tier` 选，同样按这两步跑。有尾部预算的档（R、I 系与 B4G、B4XG 等）还要传入全部在场仓位（`open_positions`）和当时的 IWM、SPY 价格（`spots`），尾部预算削减会写进 `skip`；C80G 不用。
- V、VS、VSC15 / VC2 另传 `rv20`（前一交易日收盘为止 IWM、SPY 20 日已实现波动的平均，`strategy.rv20` 从收盘价算），单笔比例乘 `strategy.vol_mult`，VSC15 / VC2 的尾部上限另乘 `strategy.cap_mult`；`--replay` 自动从日线算。
- 回放核对：R1、R2、I1、I2 在 2026-09-17 / 18 / 21 正常出单，收盘停损与门槛用手造持仓核过；B4G、B4XG、C80G 在 2026-09-18 正常出单；2026-08 → 09 的 12 个开仓日 `plan` 与回测逐单张数一致（B4、B4L、A5）。

推导、试错与复现：
[VSC15 / VC2：平静时放宽小跌尾部上限](../../.agents/notes/implemented/feature/2026-10-09-vsc-vc-tiers-vol-scaled-tail-caps.md)、
[VS 系：加 SPY 周五→周二开仓位](../../.agents/notes/implemented/feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md)、
[V 系：按波动反向定仓](../../.agents/notes/implemented/feature/2026-10-09-v-tiers-inverse-vol-sizing.md)、
[L 系重选与 E1（完整 L 执行）](../../.agents/notes/implemented/feature/2026-10-09-l-tiers-full-l-reselect.md)、
[R 系取代旧档（13:30 开仓）](../../.agents/notes/implemented/feature/2026-10-09-r-tiers-replace-current-1330-entry.md)、
[2020 起的长 EOD](../../.agents/notes/implemented/testing/2026-10-08-long-eod-2020-rerun.md)、
[在长 EOD 上重选](../../.agents/notes/implemented/testing/2026-10-08-long-eod-reselect.md)、
[在长 EOD 上继续改进](../../.agents/notes/implemented/testing/2026-10-09-long-eod-refine.md)、
[盘中分钟报价检验](../../.agents/notes/implemented/testing/2026-10-09-intraday-minute-quote-timing.md)、
[唯一口径 U 与开仓精选](../../.agents/notes/implemented/testing/2026-10-08-unified-basis-and-entry-selection.md)、
[B4G / C80G](../../.agents/notes/implemented/feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md)、
[IWM/SPY 按星期几价差组合](../../.agents/notes/implemented/feature/2026-09-28-iwm-spy-weekday-put-spread-tiers.md)、
[开平仓门槛](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-entry-exit-thresholds.md)、
[FOMC 规则与档位倍数](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-fomc-and-sizing.md)、
[广泛性检验与 alpha 账本](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-generality-and-alpha-ledger.md)、
[C 中间档](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-weekend-heavy-tier-c.md)、
[B2 进取档](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-tier-b2.md)、
[B3 持仓尾部预算](../../.agents/notes/implemented/feature/2026-09-29-b3-book-tail-budget.md)、
[B4 周五→周二吃预算余量](../../.agents/notes/implemented/feature/2026-09-29-b4-iwm-fri2-leftover-budget.md)、
[B4X 可选放大档](../../.agents/notes/implemented/feature/2026-09-29-b4x-optional-leverage-survival-cap.md)、
[B4L 行权价阶梯稳健档](../../.agents/notes/implemented/feature/2026-10-05-b4l-strike-ladder-robust-tier.md)、
[R1 稳健性体检](../../.agents/notes/implemented/testing/2026-10-05-r1-robustness-audit-neighbourhood-score.md)、
[A5 稳健档](../../.agents/notes/implemented/feature/2026-10-05-a5-iwm-fri2-filler-on-a.md)、
[跨标的验证与周二到期缺口](../../.agents/notes/implemented/testing/2026-10-05-ab-cross-asset-robustness-tuesday-gap.md)、
[C80 可选稳健档](../../.agents/notes/implemented/feature/2026-10-05-c80-weekend-heavy-robust-tier.md)。

## 试错与否决的方案

本表是历史：当时按口径 U 和"晋级三关"（6/6 双优、账本尾部不深、邻域 Calmar 更高）判定，"U 下"一列是按 U 逐行重测的结果（[试错表 U 重测](../../.agents/notes/implemented/testing/2026-10-08-u-retest-trial-table.md)）。
2026-10-09 起准入改为 L 上按杠杆分档（见结论速览的"排榜与准入"；当天前几行按的是"Calmar 高于全榜第五名"），表里被否的方向要先按 L 重跑、过现行准入才能上榜，不直接搬旧数字。
表里提到的研究脚本（`u2_*.py`、`u3_cpi.py`、`u3_entry.py` 等）在 2026-10-08 的代码清理里移除；复现某一行时用 `git checkout 4d7b11a -- IB2/sellput/explore` 取回清理前的全部脚本与输出（[代码清理](../../.agents/notes/implemented/architecture/2026-10-08-sellput-code-cleanup.md)）。

| 方向 | U 下 | 笔记 |
|---|---|---|
| 远价外窄 spread、QQQ / SOXX、参考价口径 | 维持（二.1） | [安全边际研究](../../.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md) |
| SOXL spread 的入场过滤、到期、止盈、长腿、止损、价外下限、到期阶梯 | 维持（二.2） | [spread 账户回测](../../.agents/notes/implemented/feature/2026-09-26-soxl-put-credit-spread-account-backtest.md)、[spread vs CSP 与定稿](../../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md) |
| 按"每轮赚 2%"加仓、Kelly、一轮结束再开下一轮 | 维持 | [按每轮 2% 加仓（否决）](../../.agents/notes/rejected/feature/2026-09-26-put-spread-size-for-2pct-per-round-compounding.md) |
| 合成期权延长历史、TQQQ 分散 | 维持（合成定价不重跑） | [spread vs CSP 与定稿](../../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md) |
| 周末 spread 的其他开平仓日、其他标的、IV 过滤、窄翼、FOMC / CPI 过滤、长历史压力测试 | 维持。周五→周二单做 53.7% / −13.4%，高于只做周五→周一（43.4% / −13.0%），但同窗口仍低于计划 C；SPY 计划 C 35.5% / −11.1%（Calmar 3.2，IWM 2.65），是低风险低收益而不是更差，QQQ 更差；IV / VRP 过滤都降年化；窄翼在 2024-02-13 实亏（宽 4% −39.5%、宽 2% −66.8%），否决证据更强；CPI 过滤的增益只来自 2024-02-13 一笔；长历史压力测试是合成数据，不跑。SOXL 信号拆半、周一→周三见二.3 | [周末 put spread](../../.agents/notes/implemented/feature/2026-09-26-weekend-put-spread-iwm.md) |
| SOXL 当周 + 下周分仓、止损与 Δ / VRP 平仓、第二道门槛、W2、深短腿、每天可开 | 维持（二.4） | [SOXL 开平仓日与周五快轮](../../.agents/notes/implemented/feature/2026-09-27-soxl-spread-entry-exit-friday-round.md) |
| SPX 30 天价差、尾部对冲、VIX 期权、日历价差、财报 IV 挤压、GLD / TLT、全样本选权重 | 维持。SPX 30 天（`u2_i1_spx.py`）：逐笔每 1 美元风险 +0.8% 到 +4.8%，持有到期最差一笔 −36% 到 −100%；一张宽 4% 的最大亏损 $2 万以上，$25k 开不出，加进 C80G / B4G / B4XG 最多 3/6、1/6、0/6 双优。尾部对冲：同"同日重审"行的保护 put，0/6。VIX 卖 call 价差（`u2_vix.py`）：slip 1.0 逐笔 Sharpe −0.04 到 0.05，加进三档全部 0/6。日历、GLD / TLT 维持。财报（`u2_earn.py`）：有盘口的 206 个事件里各结构均值为负（每 1 美元最大亏损 −4% 到 −17%，t −1.9 到 −3.2），另外 1011 个事件 release 里没有盘口。全样本选权重是方法问题（用到 REP），与口径无关，U 的重选只用 P0 + DEV | [IWM/SPY 按星期几价差组合](../../.agents/notes/implemented/feature/2026-09-28-iwm-spy-weekday-put-spread-tiers.md) |
| A/B 的止盈 30%–90%、按剩余天数止盈、止损、Δ / σ 距离平仓、权利金厚度门槛、VIX9D、半仓、按 −4.7% 尾部换结构 | 维持（58 个变体，0 个过三关） | [开平仓门槛](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-entry-exit-thresholds.md) |
| call 价差 / 铁鹰、EEM / SLV / XLE / GLD / TLT 周末、在尾部约束下联合重配 28 条流、CPI 规则 | call / 铁鹰、ETF 周末、CPI 维持；联合重配（`u2_i1_joint.py`）：回撤上限 18% 的点 241.1% / −17.6%，对 B4G 只 4/6 双优；21% 的点 317.3% / −21.0%，回撤比 B4XG 深，0/6；两者 REP 年化 209% / 258%，低于 B4G / B4XG 的 283% / 349%（IS 好、REP 掉） | [FOMC 规则与档位倍数](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-fomc-and-sizing.md) |
| 周末 / 周一预算分给 SPY、QQQ，平日加仓，压成本 | 维持（6 档都是 0/6） | [广泛性检验与 alpha 账本](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-generality-and-alpha-ledger.md) |
| 按"贵不贵"逐笔调仓、周末日历 / 对角、直接放大 A4 当进取档 | 维持（0/6） | [C 中间档](../../.agents/notes/implemented/feature/2026-09-28-weekday-spread-weekend-heavy-tier-c.md) |
| B2 之后：删 SPY 周四流挪预算、换翼、旧仓亏损时减新单、0.15 / 0.30Δ 短腿分层、旧仓亏损时加仓、占用上限；B3 之上的趋势 / VIX / 期限结构 / 已实现波动 / 月度到期 / 月末因素倾斜、预算按效率排序或等比例分摊 | 维持（`u2_i4_b.py`，B4G / B4XG / C80G 与父档 B4）：删周四流、挪周四预算、换翼、旧仓亏损时减仓 / 加仓、Δ 分层、占用上限对现行档 0–1/6；15 个因素倾斜里期限结构、IWM-SPY 相关（B4G / B4XG 6/6）与当日涨跌、趋势（C80G）过 R2 线，按效率排序只在父档 B4 上过线，但 U 晋级都卡在账本尾部（周五或周一同跌情景比同档深 5–14pp，`u2_i4_b2.py`）；倾斜一次试 15 个，单个过线本来也不算改进。等比例分摊见 R1 行 | [B2 后续探索（否决）](../../.agents/notes/rejected/feature/2026-09-28-b2-capital-granularity-and-tail-budget.md)、[B3 持仓尾部预算](../../.agents/notes/implemented/feature/2026-09-29-b3-book-tail-budget.md) |
| B3 之后：按隐含波动缩放的尾部情景、期权偏斜 / 期限 / put-call IV 差 / 当日涨跌 / 跳空 / IWM-SPY 相关等因素、QQQ 与 SPY 宽 4% 周末流、QQQ 周一流、周五价外保护 put、8% 宽并入 4% 宽；B4 之后：周一 / 周五 / 周四再加吃余量的流、iwm_fri2 周一平仓、按星期几放大、平滑或滞后权益定仓、削减 iwm_mon2 | 维持：按隐含波动缩放情景对现行档 0–2/6；因素倾斜同上一行；QQQ / SPY 宽 4% 周末流、QQQ 周一流、8% 宽并入 4% 宽 0/6；周五价外保护 put（`u2_i4_p.py hedge`）对现行档 0/6，只在父档 B4 上价外 5%、预算 0.1% 过 R2 线；吃余量的流里 iwm_mon3_w4 对 B4G 6/6、B4XG 5/6（年化 +12.5 / +13.4pp），但周一同跌情景深 10.5pp，U 晋级不过，其余 0–4/6；iwm_fri2 周一平仓、削减 iwm_mon2 0/6，按星期几放大 0–4/6；平滑或滞后权益定仓对现行档 0–3/6，5 日最低 / 10 日 EMA 只在父档 B4 上过线、账本尾部深约 2pp | [B4 周五→周二吃预算余量](../../.agents/notes/implemented/feature/2026-09-29-b4-iwm-fri2-leftover-budget.md) |
| B4/B4X 之后：IWM 局部选腿（相邻行权价净收入 / 风险择优）、多日流（`iwm_fri2`、SPY 旧仓）按组合状态提前平仓或替换、整数取整 / 连续松弛上界、同日新单换抢额度顺序、周五买入周度 IWM 保护 put（DTE 10–25 天、价外 7% / 10%）、盘中路线 | 维持：局部选腿是加杠杆（B4G 年化 +28.6pp、回撤深 3.6pp，0/6）；连续松弛 0/6；倒序抢额度对现行档 0/6，只在父档 B4 上过 R2 线、账本尾部深 5.7pp；提前平仓 / 替换与保护 put 见下一行；盘中路线后来用 IWM 分钟报价做了，见"1-min 盘口回测"行 | [B7 会计纠错与前沿重测](../../.agents/notes/implemented/testing/2026-09-29-b7-ledger-audit-and-frontier-retest.md) |
| 同日重审（同账户定仓）：保护 put 4 结构 × 4 预算（0.25%–2%；只占额度 / 计入尾部账本 P5 / 再加浅跌上限 P5s）、旧仓替换 G6、旧仓净持有价值、当日新单 MILP 联合分配（J1、加浅跌护栏的 J1s、账本级浅跌上限 J3） | 维持（`u2_i4_p.py`）：只占额度的保护 put 80 组 0/6，Calmar 变高最多 2/6；计入账本的最好是 B4XG 上 P3@0.5%（3/6，Calmar 5/6 更高、中位 +3.6%）；G6 0/6；替换旧仓的净价值在 5 档 × 6 条件里全为负，按季度前向检验也为负；J1 / J3 对 B4G / B4XG 0/6（回撤深 1.6–2.4pp），只在父档 B4 / B4X 上 6/6；J1s 对 B4XG 5/6 + 前沿 6/6，但周一同跌情景深 10.0pp，U 晋级不过 | [B7 会计纠错与前沿重测](../../.agents/notes/implemented/testing/2026-09-29-b7-ledger-audit-and-frontier-retest.md) |
| 跳出卖 put 的多收益源（预注册）：跨资产趋势 M1、短周期急跌回归 M3、ETF 配对回归 M2、条件买波动 M5；B4/B4X 固定拿出 10% / 20% 给新模块 | 维持：M1 / M3 与固定拿出 10% / 20% 在 B4 / B4X / B4G / B4XG 上 0/6，年化少 29–84pp（`u2_i3_a.py`）；M2 用 2000 年以来 ETF 日线重跑，零借券费下 8 个配置年化 −1.7% 到 −0.04%；M5 的 20 段触发没有一段与 B4G 最深两段回撤重叠，最近一段早 4 周结束（`u2_w.py`） | [多收益源第一轮](../../.agents/notes/implemented/testing/2026-09-30-multi-engine-round1-harness-and-results.md) |
| B4 叠加层：微型期货 delta 对冲、周二开盘到周四开盘用空闲现金持 SPY / 风险平价篮子 | 维持：delta 对冲 h 0.5 / 1.0 全部 0/6，年化少 76–133pp；周二→周四持 SPY 在 U 下回撤不加深（B4G 242.6% / −18.0%，6 个条件回撤差都在 0.25pp 内、Calmar 6/6 更高），但严格双优 2/6，篮子 0–1/6；同一窗口的 SPY 1993 → 2023-05 每周 +0.061%（t 1.5），往返 4bp 扣费后约 +1.1% / 年、压力成本下 −7.2% / 年，U 样本期是 +0.279%（t 3.2），只作前瞻线索（`u2_i3_a.py`、`u2_i3_a.py long`） | [B4 叠加层探索（否决）](../../.agents/notes/rejected/feature/2026-09-30-b4-overlays-delta-hedge-and-midweek-sleeve.md) |
| B4 空闲日条件流：急跌回补 put 价差、月末 put 价差、月末且只在周二 / 周三 | 维持（单一事件）：4 档严格双优 0–4/6、年化 −1 到 +16pp；去掉 2025-02-27 一笔或 02-20 → 03-10 的新单后，B4G 只剩 +1.1pp、B4XG +0.4pp（`u2_i3_c.py`） | [空闲日条件流（否决）](../../.agents/notes/rejected/feature/2026-09-30-b4-idle-day-conditional-streams.md) |
| 跳出 B4 框架：卖 IWM 周末 put 价差 + 买同到期 SPY / QQQ put（周末方差溢价价差），并盘点跳出框架的方向（call / 铁鹰、非权益周末、个股、SPXW、日历、VIX、联合重配、ETF 模块、对冲、条件流） | 维持：IWM 周末腿每周 Sharpe 0.85，加任何比例的 SPY / QQQ put 都降（h 0.25 时 0.73 / 0.62，h 1 时 0.20 / 0.05），最差一周 −18.1% 只改善到 −17.7%；账户层 4 档 × 12 个对冲配置全部 0/6（`u2_i3_b.py`）；盘点里的各方向在本表其他行逐项重测 | [跳出 B4 框架（否决）](../../.agents/notes/rejected/feature/2026-09-30-outside-b4-weekend-vrp-spread-and-design-map.md) |
| 新周末标的 IBIT / RUTW（ThetaData EOD）：IBIT 周末期权买卖两边与做 IWM 对冲；RUTW 代替 IWM 做周五→周一、周一→周三 | 维持（`u2_w.py`）：IBIT 周末多头跨式每 1 美元风险 −5.7%、空头 0.20Δ / 4% 价差 −2.0%，U 下 B4G 最差周末（2025-02-28）买 put 亏 37%；RUTW 周五→周一比 IWM 少赚 0.24pp（t −1.9）、最差一笔 −27.9% 对 −18.1%，周一→周三多 0.62pp（t 1.8）不显著，原 T5 门槛不过 | [新周末标的 IBIT / RUTW（否决）](../../.agents/notes/rejected/feature/2026-09-30-new-weekend-underlyings-ibit-rutw.md) |
| R1 稳健性（邻域评分）：平滑的期限结构门槛（斜坡 / 两段式）、尾部预算按比例分摊、B4 整体 × 0.9 / 1.1、其他行权价阶梯形状（0.20 / 0.25Δ、0.15 / 0.20Δ、宽度阶梯）、阶梯不加细网格上限 | 维持：平滑门槛对现行档 0/6；按比例分摊、整体 × 0.9 只胜父档 B4；阶梯形状（`u2_i2_r1.py 4d`）在 B4G / B4XG 上 0–2/6，1:2:1 阶梯放在 B4G 上（B4LG）按 R1 规则是可选档，0.20 / 0.25Δ 只在父档 B4 上晋级；阶梯配 B4 的粗情景上限（`4e`）同跌情景比 B4G 深 3–6pp | [R1 稳健性体检](../../.agents/notes/implemented/testing/2026-10-05-r1-robustness-audit-neighbourhood-score.md)、[B4L](../../.agents/notes/implemented/feature/2026-10-05-b4l-strike-ladder-robust-tier.md) |
| R2（事先定选法）：B4 尾部预算按"内在价值 + 价差市值"计、按邻域目标重选 B4 权重、C 的结构放进 B4 的细网格上限、有 iwm_fri2 之后重调 B4 的底仓倍数、C / A 加填充流 | 维持：按市值计的预算（`u2_i4.py 5a`）只胜父档 B4（k 0.92 时 6/6），对 B4G 0/6，B4G 自己改市值口径最多 4/6；按邻域重选（`5b`）从 B4 出发收的全是"周一→周二 × 0.75"（等于重新找到 G 档），从 B4G 出发得 180.3% / −14.3%，对 B4G 0/6、REP 230% 对 283%；C 结构进细网格 0/6；底仓倍数在 B4 上 1.10–1.12 优于 1.14，B4G 的 1.14 维持；填充流（`5e`）里 C + iwm_fri2 只胜父档 C，对 C80G 0/6，A 的其他 5 条不胜 A5 | [R2 轮否决项](../../.agents/notes/rejected/feature/2026-10-05-r2-net-budget-reweight-c-structure.md)、[A5](../../.agents/notes/implemented/feature/2026-10-05-a5-iwm-fri2-filler-on-a.md) |
| 跨标的验证之后：FOMC 规则只管 h ≤ 2、持有期含 CPI 不开、C × 1.24 替代 B4、按 σ 定宽度或按跨标的改 Δ、GLD / TLT / SLV 与 7 只大型股的一 / 三 / 五到期周期权 | FOMC 只管 h ≤ 2、CPI 维持；C × 1.24 按规则过线但周五浅跌尾部深 3–10pp，不升默认；按 σ 定宽度、改 Δ 对现行档 0/6（0.25Δ 是加杠杆，`u2_i4.py 6d`）；周期权（`u2_xa_6e.py`）GLD / TLT / SLV 周五→周一合计每 1 美元风险 −0.28%（t −0.3），7 只个股 +0.33%（t 0.2）、周一→周三 −2.3%，同口径 IWM / SPY 周五→周一 t 10.2 / 8.1，维持 | [跨标的验证与周二到期缺口](../../.agents/notes/implemented/testing/2026-10-05-ab-cross-asset-robustness-tuesday-gap.md) |
| 到期与平仓（IBKR 规则）：到期任其交割、次日开盘清掉、整单平的旧规则、开更远到期提前平、多日流按状态动态平仓（日历 / 事件 / 线性 / 树 / VRP）、按 VIX / 已实现波动 / 报价缩放的到期带 | 维持 MIN_0.25%（`u2_expiry_models.py`、`u2_closeday.py`）：任其交割对 B4G / B4XG / C80G 年化 −6 到 −31pp、回撤深 15–23pp；整单平旧规则 0/6；同一出场日开更远到期，9 条流里 8 条每笔更低，spy_fri1_w +0.02pp（t 0.2）；动态平仓里 P5 / P2 在个别档 6/6 但只多 0.3–1.0pp，它们的 IS 增益 ≤ 0、事先不会入选；动态到期带对同一决策代理的固定 0.25% 全部 0/6 | [IBKR 到期处理](../../.agents/notes/implemented/feature/2026-10-05-ibkr-expiry-handling-short-buyback.md)、[动态平仓与动态到期带](../../.agents/notes/rejected/feature/2026-10-05-dynamic-state-exit-and-expiry-band.md) |
| B4G / C80G 之后（事先定选法）：周一→周二降权后整体 × k 补年化、只收紧周一尾部上限、把周一预算挪给周一→周三 | 维持（`u2_i2_g.py`）：G 档之上再 × k 对现行档 0/6（只加杠杆，前沿优势 ≤ 0）；收紧周一上限在 B4G / B4XG 上几乎不改一单，在父档上年化少 24–100pp；预算挪给周一→周三全部只胜父档，对现行档 0/6、回撤深 5–15pp | [B4G / C80G](../../.agents/notes/implemented/feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md) |
| 开仓择时（2026-10-08）：在 ^RUT 长历史（2006-07 → 2023-05，期权回测没用过，前后两半都要成立）上扫 VIX、VIX/VIX3M、VIX9D/VIX、VVIX、SKEW、前 1 / 5 日涨跌、20 日均线偏离、已实现 / 隐含波动、VIX 1 / 5 日变化（88 格）与 CPI 日——按隐含波动归一化后没有一个稳定预测跳空；"VIX 高不开"只对 % 跌幅成立，期权样本里高 VIX 的周反而全组最赚（最差一笔为正）；CPI 窗口 2006–2014 尾部更浅、2015–2023 更深 | U 下做的 | [唯一口径与开仓精选](../../.agents/notes/implemented/testing/2026-10-08-unified-basis-and-entry-selection.md) |
| 闲置现金按 IBKR 规则计息（2026-10-08；K1 利息进权益加仓、K1s 不加仓、K2 全额按 ^IRX、K3 利率 −2pp，另加本金 × 1.01 安慰剂） | K1s 三档都过三关（年化中位 +2.5pp、回撤更浅、账本不深、邻域 Calmar 更高）；K1 年化中位 +8 到 +13pp、邻域 Calmar 三档更高，但个别条件回撤深 0.3–0.4pp、账本深 0.45–0.5pp，与安慰剂的取整噪声同量级（安慰剂回撤 −0.39pp、账本 +0.34pp、双优 0–2/6），按 0.1pp 容差不晋级；不计入 L（`u3_cash.py`） | [闲置现金利息](../../.agents/notes/implemented/testing/2026-10-08-u3-idle-cash-interest.md) |
| CPI 公布后一天卖 put 价差（2026-10-08；公布当天收盘开、次日到期，0.20Δ / 宽 4%，SPY 或 IWM + RUTW 补位，单笔 2% / 4% / 6% 排最后；另测 FOMC 会后一天） | 维持：逐笔 SPY +1.46%（t 3.4，胜率 91%，最差 −7.6%）、IWM +1.77%（t 2.4），但每年只有约 10 笔，加进三档年化中位只多 0.5–3.3pp、回撤不变，18 个组合双优 1–5/6、账本深 0.1–1.3pp（与取整噪声同量级），没有过三关；FOMC 会后一天 t 0.3（`u3_cpi.py`） | [CPI 后一天（否决）](../../.agents/notes/rejected/feature/2026-10-08-post-cpi-day-put-spread-stream.md) |
| 周末风险拆两个时点开（2026-10-08；iwm_fri1_w4 的 25% / 50% 挪给周四收盘开、周一到期的 iwm_thu2_w4，同 0.20Δ / 宽 4%，总风险不变） | 维持：周四开的单逐笔 +1.83%（t 1.8），最差 −97.7%（2024-08-01 开，周五非农暴跌；那个周五期限结构门槛没让开仓）；三档年化中位少 16–67pp、回撤深到 −14% 至 −34%，双优 0/6，账本深 7–16pp，邻域 Calmar 全部更低。周五收盘开仓用的是最新的门槛信息，提前一天开就丢了它（`u3_entry.py`） | [周四 / 周五拆开开仓（否决）](../../.agents/notes/rejected/feature/2026-10-08-split-weekend-entry-thu-fri.md) |
| 1-min 盘口回测（IWM 流） | 已做：15:50 盘中执行与 EOD 差在噪声内；盘中止损 / 触价 / 止盈、盘中訊號择时、持仓量訊號全否；午后 13:30 开仓每笔 +0.3%–0.5% / 1 美元风险，已用于 R 系与 L。SPY 周四流 2022 起重验仍是 15:50 最好；挂单开仓、分批进出、按流挑平仓规则也都不赢现行（`intraday/s17_exec.py`：挂单省下的价差被逆向选择吃掉，分批在 $25k 下整数合约分不了批）。SPY 2021 缺分钟数据 | [盘中分钟报价检验](../../.agents/notes/implemented/testing/2026-10-09-intraday-minute-quote-timing.md)、[盘中盘口提案](../../.agents/notes/proposed/testing/2026-09-26-sell-put-intraday-quote-backtest.md) |
| 长 EOD 上改进 R 系（2026-10-09，向前滚动判）：停损 1 / 1.5 / 3 倍、每个开仓位 2 个结构、扩网格单独用、回撤 > 10% 半仓、按 VIX 定仓、200 日均线、新旧档各半、资金效率打分不分级 | 维持：停损 2 倍以外的停损倍数、2 个结构、扩网格、回撤刹车、VIX 定仓、均线（样本外分数 0.03–2.67，低于采用组合的 2.90–3.18）；新旧各半同跌 12% 在场亏损 −80% 超过角色上限；资金效率打分不分级时同跌 3% 就用满尾部预算 | [在长 EOD 上继续改进](../../.agents/notes/implemented/testing/2026-10-09-long-eod-refine.md) |
| 完整 L 执行上的选法与集成（2026-10-09，`intraday/s16_lsel.py`）：只平均 L 选法各折选择（E_L）、三种选法平均后再 × 1.5 / 2 | L 下做的：E_L × 1 / 1.5 / 2 Calmar 2.52 / 2.43 / 3.02，E_ALL × 1.5 / 2 为 2.47 / 2.58，低于准入线（E_L × 2 的 3.02 高于第五名但与 L1 同结构、回撤 −22.7% 更深，按事先定的只收 E_ALL × 1）；16 条流在分级尾部上限下挤额度，放大后回撤加深比收益快 | [L 系重选与 E1](../../.agents/notes/implemented/feature/2026-10-09-l-tiers-full-l-reselect.md) |
| L 系按波动定仓（2026-10-09，`intraday/s18_invvol.py`）：当天新单 × clip(τ / X, 0.5, 1.5 或 2.0)，X = 前一交易日 VIX 或 IWM、SPY 20 日已实现波动，τ = 训练段中位数 | 已实现波动、上限 1.5 收为 V 系；VIX 版 Calmar 4.03 / 4.80 / 4.64 但向前滚动连乘低于 L 系（×2.28 / ×2.93 / ×4.24 对 ×2.19 / ×3.16 / ×4.70），上限 2.0 与 1.5 相近（V15 4.70 对 4.85），不收 | [V 系：按波动反向定仓](../../.agents/notes/implemented/feature/2026-10-09-v-tiers-inverse-vol-sizing.md) |
| V 系定仓的三种细化（2026-10-09，`intraday/s19_vsel.py`–`s21_tsover.py`）：选档里带定仓重选、换波动估计（10 / 60 日、max(5, 20 日)、EWMA，训练段挑）、VIX / VIX3M 倒挂再减仓 | 维持 V 系：带定仓重选的比例更大，F2、F3 与保留段更差（V15 版 Calmar 3.77）；别的估计每折挑的都不一样，向前滚动连乘都低于 20 日；倒挂减半把 F3 回撤 −8.3% 降到 −5.3%，但 L 全段 Calmar 三档都更低 | [V 系定仓细化（否决）](../../.agents/notes/rejected/feature/2026-10-09-v-tiers-sizing-refinements.md) |
| 选档加 SPY 周五→周二开仓位（2026-10-09，`intraday/s22_sf2.py`）：`u_long_select` 的 `sf2` 变体重选，比 V 系 | 收为 VS1 / VS15（Calmar 4.66 / 5.79、向前滚动连乘更高、最差一折相同）；× 2 Calmar 4.56 低于 V2，不收。领先集中在 2023，VS15 保留段回撤 −13.0% 比 V15 深 | [VS 系：加 SPY 周五→周二开仓位](../../.agents/notes/implemented/feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md) |
| 持有到期的流同到期加卖 call 价差（铁鹰，2026-10-09，`intraday/s23_condor.py`）：Δc 0.10–0.25、宽 1%，风险按铁鹰真实最大亏损，训练段挑 Δc | 不收：单独的 call 价差除 IWM 周五→周一外每 1 美元风险亏 0.1%–3.7%（2022 熊市反弹周与 put 的回撤期重叠），加翼后 L Calmar 三档掉到 1.5–3.3；训练段挑 Δc 时终选多半挑"不加"，VS15 挑了 0.10、Calmar 3.21 | [铁鹰 call 翼（否决）](../../.agents/notes/rejected/feature/2026-10-09-iron-condor-call-wing.md) |
| 选档爬山目标改成去掉最好一年（2026-10-09，`intraday/s24_trim.py`，`U_VARIANT=...+sf2+trim`）| 不收：最差一折回撤三档都浅 3–5pp、× 1.5 / × 2 的 L Calmar 6.21 / 5.15，但向前滚动连乘低于 VS（×2.45 / ×3.52 对 ×2.59 / ×3.79），× 2 保留段 Calmar 低于 V2；是用收益换回撤 | [选档去掉最好一年（否决）](../../.agents/notes/rejected/feature/2026-10-09-selection-trim-best-year.md) |
| 平静时按波动放宽小跌情境的尾部上限（2026-10-09，`intraday/s25_capvol.py`，`unified.run(cap_scale=...)`）| 按事先定的标准不收，用户决定仍收为 VSC15 / VC2：三档 wf 都更赚，VS15 版 L Calmar 6.02、保留段 134.1% / −9.7%（13.84 对 8.88）、6 年都不低，只差最差一折回撤 −12.2% 对 −11.8%；V2 版 Calmar 5.47、保留段 Calmar 18.16 对 18.27；代价是同跌 3% 的最坏情景 −25% → −31% | [尾部上限随波动放宽（标准判否）](../../.agents/notes/rejected/feature/2026-10-09-vol-scaled-tail-caps.md)、[VSC15 / VC2](../../.agents/notes/implemented/feature/2026-10-09-vsc-vc-tiers-vol-scaled-tail-caps.md) |
| 反向罗素配对：卖 RUTW 有限风险 put spread、买配比 IWM put | 维持：6 个条件年化 −38% 到 −72%，回撤 −80% 到 −99%（`u2_i3_b.py n7`） | [同因子保护、反向配对与盘中数据依赖](../../.agents/notes/implemented/testing/2026-09-29-same-index-hedge-and-intraday-data-gate.md) |
| IWM 卖方搭配同到期 RUTW put（同罗素因子保护，h = 0.5 / 1） | 维持：4 档 × 2 个 h 全部 0/6；B4 半对冲 82.1% / −23.3%（Calmar 3.5，B4 6.9），h = 1 时年化 −12% 到 +19%（`u2_i3_b.py`） | [同因子保护与盘中数据依赖](../../.agents/notes/implemented/testing/2026-09-29-same-index-hedge-and-intraday-data-gate.md) |
| 新支付结构与信用信息：卖一买二 put 反向价差、原价差加上行 call、HYG/TLT 与 XLF/SPY 残差信号（只用 2023-06 前数据训练） | 维持：卖一买二与加上行 call 在 72 个配对筛选里 0 个通过，账户层 4 档全部 0/6（卖一买二年化转负）；信用信号在 U 样本里 7 天达到 2 × 训练事件率（2024-04-16、2024-08-02 / 05、2024-12-18、2025-04-04 / 07 / 08），这些天 U 各档都没有新单，规则零动作、6 个条件与基线相同（`u2_i3_b.py n4`） | [第二轮研究与费用对齐](../../.agents/notes/implemented/testing/2026-09-29-payoff-shapes-credit-information-round2.md) |

## 代码

| 位置 | 对应 |
|---|---|
| `margin.py`、`options.py`、`margin_<T>.ipynb`、`bt_<T>.ipynb` | 二.1 |
| `spread.py`（`FINAL`）、`spread_SOXL.ipynb`、`make_notebooks.py` | 二.2 |
| `explore/weekend/` | 二.3（本地目录，不进 git） |
| `explore/soxl_timing/` | 二.4（`u2_select.py`、`u2_wrap.py` 与它们用的 `s02` / `s05` / `s09` / `s10` 库，[报告](explore/soxl_timing/u2_REPORT.md)） |
| `explore/spread/` | SOXL 的 L 回测（`l_long.py`，股价预检 `l_long_probe.py`；输出 `l_long_*.csv`），以及二.1 / 二.2 / 二.4 按 U 的重跑与选参（`u2_oldk.py`、`u_expiry.py`、`u_combo.py`、`u2_final_grid.py`、`u2_cands.py`、`u2_filters_ladder.py`、`u2_neighborhood.py`、`u2_sizing.py`） |
| `explore/opt/`（`strategy.py`、`plan.py`、`tail.py`） | 二.5 的档位定义、实盘出单、尾部预算；其余是回测底层（`final.py`、`bt.py`、`books.py`、`chain.py`、`g_lib.py` 等） |
| `explore/opt/r1_robust/`、`explore/opt/b2_gate_research/gate_lib.py` | 回测引擎底层：流定义、成交与门槛、日历（`lib.py`、`gate_lib.Offline`）与邻域抽样（`robust.draws`） |
| `explore/ab_xasset/` | L 与 U 的引擎（`unified.py`、`r3_gapaware.py`、`gapfill.py`、`expiry_rule.py`）；2020 起的长 EOD（`u_long.py`，面板在 `long/`）、在长 EOD 上重选与继续改进（`u_long_select.py`、`u_long_refine.py`；`U_EXEC=i1330` 即 L 的 IWM 13:30 执行）；U 下的 README 旧数字与重选（`u_readme.py`、`u_chain.py`、`u_kcheck.py`、`u_select.py`、`unified_g.py`、`unified_nb.py`）、跨标的验证（`panel.py`、`cells.py`、`analyze.py`、`transfer.py`）、按周重抽与尾部次数（`realperf.py`）、开仓择时预筛（`entry_scan.py`）、闲置现金利息（`u3_cash.py`）；新环境先跑 `u2_rebuild_caches.py`。见目录里的 [README](explore/ab_xasset/README.md) |
| `explore/intraday/` | IWM 1 分钟报价的研究缓存（`iq.py`）、盘中路径面板（`ipaths.py`）、盘中版回测（`isim.py`）、平仓规则（`rules.py`）、IWM 13:30 成交表（`s12_resel.py build`）、SPY 15:50 成交表（`l_spy1550.py build`，完整 L 执行）、L 榜（`s15_lbasis.py`）与 S1–S25 实验脚本。见目录里的 [README](explore/intraday/README.md) |
| `explore/theta_raw_refresh/`、`explore/theta_benchmark/` | 数据下载的重新校验与基准（不属于策略） |
| `test_sellput.py`、`test_spread.py` | 离线单测 |

2026-10-08 起只留现行策略要用的代码：否决方向的研究脚本、合成定价（`explore/synth/`）、多收益源（`explore/multi_engine_research/`）与它们的输出都已移除，清单与取回方法见[代码清理](../../.agents/notes/implemented/architecture/2026-10-08-sellput-code-cleanup.md)。
复现命令在各笔记的 Verification / 测试一节；笔记里提到的已删脚本按上面的方法取回。
