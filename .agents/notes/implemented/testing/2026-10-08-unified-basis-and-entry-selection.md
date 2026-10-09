# Agent Note: 唯一口径 U——挂牌缺口补位 + 完整 FOMC 日历 + 到期成本合成一个口径；默认档换成 C80G / B4G；开仓择时门槛在长历史上都不稳

Status: implemented

## Problem

到 2026-10-08 为止，A/B 各档有三套数：

- README 口径：只用当时挂牌的 IWM 期权。IWM 周二到期 2024-04 才挂牌，此前 iwm_mon1、iwm_mon1_w4、iwm_fri2 一笔都没有，回测躲过了 2024-02-13（CPI，^RUT −3.96% / IWM −4.11%）。
- 补缺口口径：用 RUTW 补上这段（[跨标的验证](2026-10-05-ab-cross-asset-robustness-tuesday-gap.md)），只报 $100k / $1M。
- 到期处理口径：扣 IBKR 规则下买回短腿的成本（[到期处理](../feature/2026-10-05-ibkr-expiry-handling-short-buyback.md)），回测表里不扣、另报。

档位比较可以挑对自己有利的那个口径，所以三个口径并存本身就是缺陷。B4 / A5 是在 README 口径上晋级的，而这个口径缺数据。用户要求合并成一个最接近实盘的口径，并问：旧口径收益更高，是不是说明开仓不能无脑开，精选开仓能不能再提升。

## Decision

### 1. 唯一口径 U（`IB2/sellput/explore/ab_xasset/unified.py`）

> 2026-10-09 起排名口径改为实盘口径 L（2020-12 起整段、IWM 13:30 分钟报价成交、$25k / slip 0.5 一组数），见[实盘口径 L 与准入线](../process/2026-10-09-exploration-objective-calmar-gate.md)。U 的补位、到期、成交规则沿用到 L；U 的窗口和 6 个条件不再用于排名。

- 数据：IWM / SPY 真实 EOD 盘口；IWM 周二到期挂牌前，周一→周二、周五→周二流用同一指数 RUTW 同参数的真实成交补位。补位单单独成流、紧跟原流抢额度，尾部情景与 IWM 同跌，按 **0.1 张取整**（RUTW 一张约等于 10 张 IWM），所以 $25k 也能报，且与 IWM 的取整颗粒度一致。
- 日历：FOMC 用补上 2023-06-14 的完整版（events.parquet 漏了这一天；旧的 readme / patched 两套日历只留 patched）。
- 到期：按 `expiry_rule.py` 的 MIN_0.25% 把买回短腿的成本计入净值；RUTW 补位单现金结算，零成本。
- 账户与主数：$25k、整数张、不算利息、slip 0.5。稳健性：slip ∈ {0.5, 1.0} × 资金 ∈ {$25k, $100k, $1M}，共 6 个条件。
- 接口：`unified.run(weights, scen, caps, slip, capital, trade_filter=None)`、`unified.run_tier(tier)`。新候选只按 U 报数，另附邻域（`r1_robust/robust.draws`）与账本尾部。
- README 全文的回测数字按 U 重跑（`ab_xasset/u_readme.py`：二.3、二.5 的条件表、分年、两两对比、按周重抽、邻域、开仓规则消融、门槛平移、起步月份、换标的、账本尾部）。二.5 各档的比例、倍数、上限随后也在 U 上重选（`u_chain.py`、`u_kcheck.py`、`u_select.py`，现行档不改）；"试错"表逐行的 U 重测见[试错表 U 重测](2026-10-08-u-retest-trial-table.md)。
- SOXL（二.2、二.4）没有挂牌缺口、不用 FOMC 日历，U 只改到期处理：两腿都价内按行权 / 被行权 $0 佣金，夹在两行权价之间或离短腿 < 0.25% 时按到期日盘口买回短腿（`explore/spread/u_expiry.py` 的 `apply_u`，在 `spread.simulate` 之前改逐笔表；`u_combo.py` 用于 C + W1）。CSP 被行权是现金担保，只省佣金。
  结果：FINAL 29.7% → 27.6%（回撤 −14.7% 不变），C 8% + W1 15% 79.8% → 76.4%。计划 C（二.3）按二.5 的面板重跑：71.2% / −12.4% → 58.6% / −22.1%，最深一天同样是 2024-02-13。

### 2. U 口径下的档位（$25k、slip 0.5）

| 档 | 年化 / 回撤 | Calmar | 6 条件双优（支配） |
|---|---|---|---|
| **C80G 稳健**（默认，替代 A5） | 112.4% / −10.0% | 11.2 | A、A4、A5 |
| **B4G 进取**（默认，替代 B4、C） | 214.8% / −18.1% | 11.9 | A、A4、A5、B、C、C80 |
| **B4XG 放大**（可选，替代 B4X） | 268.1% / −20.8% | 12.9 | B4 |
| B4LG（只作记录） | 216.3% / −17.0% | 12.8 | – |
| B4X / B4 / B4L | 300.2% / −39.3%、239.0% / −34.6%、237.5% / −34.0% | 7.6 / 6.9 / 7.0 | – |
| C / C80 / A5 | 170.6% / −25.4%、123.6% / −20.1%、108.3% / −29.7% | 6.7 / 6.2 / 3.6 | – |

- B4XG = B4X 的周一→周二 × 0.25，尾部情景与"在场亏损 ≤ 95%"上限沿用 B4X（`strategy.TIERS["B4XG"]`）。U 下 m 网格（6 条件中位 Calmar）：m = 0 / 0.1 / 0.2 / 0.25 / 0.3 / 0.5 / 0.75 为 12.6 / 12.9 / 12.8 / 12.3 / 11.6 / 9.7 / 8.1。
- 邻域（U，$25k，40 次配对，权重 ±10%、上限 ±5%）：B4XG 对 B4 100% 双优（中位 256.6% / −20.1% 对 224.0% / −33.1%）；B4G 对 B4、C80G 对 C80 的 Calmar 100% 更高；C80G 对 A5 82% 双优。
- 改默认的依据：U 是唯一口径，C80G、B4G 在 6/6 条件下支配原默认档 A5、C，B4XG 支配 B4。B4G 对 B4 不是双优（B4 年化高 24pp），但回撤约减半，Calmar 11.9 对 6.9。

### 3. 旧口径收益更高，不是选择能力

旧口径的超额来自 2024-04 前的周一→周二"被迫"没开。这段在 RUTW 上平均每笔 −3.74%（每 1 美元风险，13 笔，含 2024-02-13）。这是数据缺口，不是信号。

于是另查了一遍：有没有事前可知的开仓门槛，能挡住这类周（`entry_scan.py`）。

- 只用 ^RUT / VIX 族真实日线、2006-07 → 2023-05（期权回测没用过的那段），按流的窗口（周五→周一 / 周二、周一→周二 / 周三）、现行门槛先过。
- 11 个特征 × 两侧 × 两档分位（10% / 20%）× 4 个窗口 = 88 格；入选条件事先定为前后两半（2006–2014 / 2015–2023）都满足"被挡组跌 ≥ 2% 的频率 ≥ 2 × 留下组，且被挡组每半至少 3 次"。
- 只有"VIX 高（约 > 22–25）不开"在 4 个窗口上通过。看过结果后改成按隐含 σ 归一化的目标（z = 涨跌 / (VIX·√(h/252))，短腿按 Δ 放，跟着隐含波动走）：88 格只剩 1 格勉强过线，且深跌目标方向相反，判为噪声。
- 拿"VIX 高不开"到期权样本上检验：5 个指数、6 个格子，高 VIX 组逐笔收益都是低 VIX 组的 2–4 倍，最差一笔为正（权利金厚）。否决。
- CPI 日：发布日取自 ALFRED 的 CPIAUCSL vintage dates（每年 2 月较早的那个是季节因子修订，去掉；`ab_xasset/cpi_dates.csv`）。含 CPI 的周一→周二窗口，2006–2014 深跌（z ≤ −2）0/15、平常 3.4%；2015–2023 是 4.8%（21 次）对 3.2%。方向不一致，否决。

结论：能做的"精选"在结构层面，即少做每单位风险最弱的流（G 系），而不是按日择时。

### 部分取代的笔记（各篇 Consequences 已加回链，Decision 原样保留）

- 默认档：[B4](../feature/2026-09-29-b4-iwm-fri2-leftover-budget.md)、[B4X](../feature/2026-09-29-b4x-optional-leverage-survival-cap.md)、[B4L](../feature/2026-10-05-b4l-strike-ladder-robust-tier.md)、[C](../feature/2026-09-28-weekday-spread-weekend-heavy-tier-c.md)、[A5](../feature/2026-10-05-a5-iwm-fri2-filler-on-a.md)、[C80](../feature/2026-10-05-c80-weekend-heavy-robust-tier.md)、[B4G / C80G](../feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md)。它们的结构、选参与尾部证据仍成立，只是默认 / 可选的地位按 U 重排。
- 报数口径：[跨标的验证](2026-10-05-ab-cross-asset-robustness-tuesday-gap.md)（补缺口另报）、[真实表现体检](2026-10-05-real-performance-audit-tails-expiry-cost.md)与 [IBKR 到期处理](../feature/2026-10-05-ibkr-expiry-handling-short-buyback.md)（到期成本另报）、[R1](2026-10-05-r1-robustness-audit-neighbourhood-score.md)（12 个条件）。工具与证据仍有效，口径并入 U。
- 报数：[SOXL spread 账户回测](../feature/2026-09-26-soxl-put-credit-spread-account-backtest.md)、[spread vs CSP](../feature/2026-09-26-put-spread-vs-csp-per-round.md)、[SOXL 周五快轮](../feature/2026-09-27-soxl-spread-entry-exit-friday-round.md)、[计划 C](../feature/2026-09-26-weekend-put-spread-iwm.md)。规则不变，README 的数按 U 重跑。

## Alternatives considered

- **保留 README 口径为主、补缺口与到期成本作附表**：最强的理由是旧口径数据最"纯"，全是 IWM 自己的成交，没有替身。否决：它缺了样本期内真实发生过的最大周一→周二跳空，并且所有档位都在它上面选，比较时系统性偏向周一→周二重的档位。替身 RUTW 是同一指数，配对日 ror 相关 0.96，价差更宽，偏保守。
- **RUTW 补位按整数张**（gapfill.py 原法，只报 $100k / $1M）：最强的理由是不需要假设可分合约。否决：RUTW 只是 IWM 在缺口段的替身，按 IWM 的颗粒度取整才贴近"当时若有 IWM 周二到期会怎么开"；$25k 是用户的主口径，整数 RUTW 在 $25k 开不出来。
- **继续两套日历（readme / patched）**：最强的理由是条件多一倍，稳健性看得更全。否决：2023-06-14 是真实的 FOMC 决议日，漏掉它的日历是错的，不是另一种合理设定。
- **U 口径下重新优化全部流的权重**：最强的理由是旧权重是在旧口径上选的。没做：U 与旧口径只差一段 10 个月的补位和到期成本，最大的差异集中在 2024-02-13 一天；在 U 上全权重重选等于对着这一天拟合。G 系只改一个旋钮（m），而且有跨标的、逐笔的独立证据。
- **"VIX 高"反向用作加仓信号**：期权样本里高 VIX 的周全赚，但只有 8–10 次（多在 2025-04 之后），长历史又说这些周跌得更多。没做。

## Consequences

- **收益**：
  - 一个口径、一张表，档位之间不再能挑口径比较。旧默认档 A5 在 U 下只有 108.3% / −29.7%，被 C80G、B4G 同时支配；这在旧口径里完全看不到。
  - 进取档从 B4（U：239% / −35%）换成 B4G（215% / −18%）；想要更高年化的用 B4XG（268% / −21%），它在 6/6 条件和邻域里都支配 B4。
  - 回答了"精选开仓"：查过的择时门槛都不稳，避免了按 2024-02-13 一天拟合出一条 CPI 或 VIX 规则。
- **代价与已知上限**：
  - U 下 Sharpe 比旧口径低（2024-02-13 进了净值），和旧文档里的数不能直接比。
  - G 系的 m 与默认档的切换都用了全段数据；REP 不算严格样本外。
  - 周末尾部没动：B4G 周末同跌 3% / 4.7% 在场约 −44% / −73%；B4XG 继承 B4X 的周末尾部，1997-10 式的周末最多约 −94%。样本里没有过门槛、跌 ≥ 3% 的周末（长期预期约 1.8 次），U 的回撤仍偏乐观。
  - RUTW 补位段 2024-07 缺一个月数据（在 IWM 挂牌之后，不影响补位）。
  - 二.5 正文的比较数字已全部按 U 重算（`u_readme.py`），比例 / 倍数 / 上限也在 U 上重选；"试错"表每一行的 U 判定见[试错表 U 重测](2026-10-08-u-retest-trial-table.md)。
  - 重访信号：IWM 周二到期的样本攒到覆盖 2024-02 之前同等长度后，补位段可以退役；任何暴露窗口出现罗素 ≥ 3% 的跳空，按 U 重算全部档位。

## Verification

在 `IB2/sellput/explore/ab_xasset/` 运行（`PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B <脚本>`），只读本地缓存（CPI 日期表除外，已落盘为 `cpi_dates.csv`）：

- `unified.py` → `out/unified.csv`（`strategy.TIERS` 全部档位 × 6 个条件）。`unified_g.py` → `out/unified_g.csv`（B4XG、B4LG）。`unified_nb.py` → `out/unified_mgrid.csv`、`out/unified_nb.csv`。
- `unified.run` 复用 `r3_gapaware.build / portfolio` 与 `expiry_rule.adjust`；同一套函数在不补位、不扣成本、readme 日历时复现旧口径 B4 $25k 271.85% / −17.16%，扣成本时复现 260.7%（见 [B4G / C80G](../feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md) 的 Verification）。
- `u_readme.py`（约 5 分钟）→ `out/u_readme_{cond,year,pairs,boot,tail,rules,start,xfer}.csv`：README 二.3 / 二.5 的全部数字。
- `IB2/sellput/explore/spread/` 下 `u_expiry.py`、`u_expiry_bullets.py`、`u_combo.py` → `u_expiry_*.csv`、`u_combo_*.csv`：二.2 / 二.4。关掉 `apply_u` 时逐值复现旧数（FINAL 29.7% / −14.7%，C 8% + W1 15% 79.8% / −21.7%）。
  二.2 的研发段一列沿用 `spread_SOXL.ipynb` 从 2024-01-02 起步的数据路径，全段与 P0 / DEV / REP 用 `load_local`；两条路径的 DEV 略有差别（旧口径 28.5% 对 29.6%）。
- `entry_scan.py` → `out/entry_scan.csv`、`out/entry_scan_days.parquet`；σ 归一化扫描结果在 `out/entry_scan_z.csv`。
- `plan.py --tier B4XG --equity 25000 --replay 2026-09-18`、`--tier B4G`、`--tier C80G` 正常出单。
- 改写前的 README 备份在 `ab_xasset/out/README_before_unified_2026-10-08.md`。
