# IB2 策略结果汇总

口径与怎么算进步见 [AGENTS.md](AGENTS.md)，代码与命令见 [scripts/README.md](scripts/README.md)，过程在各 issue。

**默认档 IWMWG60，风险上限 c = 0.5**（用户 2026-10-13 定，[#97](https://github.com/silverwolfxai/i/issues/97)）。本文件只留有代表性、还有用的档；其余变体的数字在各 issue 与 git 历史里，方向结论见[已否方向](#已否方向)。

## 总览（按全段 Calmar 排）

都在 `IB2/scripts` 框架下回测：真实报价、市价单按对手价成交、限价单真实报价触及才成交、整数张，到期按标的收盘价的内在价值现金交割。
本表由 `python -m scripts evaluate` 写入 `scripts/results.csv` 后生成（`python -m scripts result` 只按 csv 重写本表），不手改。

<!-- overview:start -->
| # | 策略 | 状态 | 全段年化 / 回撤 | 全段 Calmar | 全段 Sharpe | IS 年化 / 回撤 | OOS 年化 / 回撤 | $1M 全段年化 / 回撤（Calmar） | 同跌 3% / 12%（IS） | 退回 EOD 成交 | 成交笔数 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | IWMWG60FULL | 对照 | 375.1% / −33.8% | 11.11 | 2.53 | 223.8% / −32.4% | 2900.1% / −33.7% | 375.4% / −33.8%（11.12） | −130.4% / −130.4% | 0.0% | 168 |
| 2 | IWMWG60FBRVCD | 对照 | 104.5% / −10.9% | 9.61 | 3.31 | 85.3% / −10.8% | 221.3% / −10.8% | 105.5% / −10.9%（9.68） | −44.1% / −53.0% | 0.0% | 216 |
| 3 | IWMWG60FBRVC | 对照 | 97.3% / −10.7% | 9.07 | 3.24 | 79.2% / −10.7% | 206.5% / −9.6% | 98.4% / −10.9%（9.03） | −43.9% / −52.9% | 0.0% | 230 |
| 4 | IWMWG60FBRVR | 对照 | 86.6% / −9.7% | 8.91 | 3.23 | 69.8% / −9.1% | 187.6% / −9.6% | 87.5% / −9.7%（9.00） | −43.3% / −53.0% | 0.0% | 231 |
| 5 | IWMWG60FBRVC5 | 对照 | 94.8% / −10.7% | 8.84 | 3.15 | 77.8% / −10.7% | 197.6% / −7.8% | 96.0% / −10.9%（8.80） | −43.9% / −51.2% | 0.0% | 234 |
| 6 | IWMWG60FBC555 | 对照 | 97.3% / −12.2% | 7.97 | 3.10 | 82.3% / −12.2% | 183.9% / −9.2% | 98.1% / −12.4%（7.94） | −36.1% / −45.3% | 0.0% | 233 |
| 7 | VS15M5XRS3IM1W2 | 历史 | 66.5% / −8.4% | 7.96 | 3.08 | 56.0% / −8.4% | 123.6% / −8.3% | 67.9% / −8.4%（8.10） | −32.1% / −49.9% | 0.0% | 372 |
| 8 | IWMWG60FB | 候选 | 84.4% / −10.7% | 7.89 | 3.10 | 71.7% / −10.7% | 155.5% / −8.3% | 85.4% / −11.2%（7.66） | −32.3% / −40.5% | 0.0% | 232 |
| 9 | IWMWG60FBC51 | 对照 | 86.7% / −11.2% | 7.77 | 3.10 | 73.6% / −11.2% | 158.8% / −8.3% | 87.7% / −11.4%（7.71） | −32.9% / −41.2% | 0.0% | 232 |
| 10 | IWMWG60RVC5 | 对照 | 57.0% / −9.0% | 6.36 | 2.66 | 37.1% / −9.0% | 197.6% / −7.8% | 57.8% / −9.1%（6.36） | −43.6% / −48.0% | 0.0% | 162 |
| 11 | **IWMW** | 可选 | 52.7% / −8.4% | 6.29 | 2.72 | 40.0% / −8.4% | 127.3% / −8.3% | 53.4% / −8.4%（6.36） | −32.6% / −40.6% | 0.0% | 154 |
| 12 | IWMWG60RVC | 对照 | 59.0% / −9.7% | 6.09 | 2.78 | 38.2% / −9.1% | 206.5% / −9.6% | 59.8% / −9.7%（6.15） | −43.8% / −52.9% | 0.0% | 154 |
| 13 | IWMWG60C55 | 对照 | 58.7% / −9.9% | 5.96 | 2.57 | 40.6% / −9.9% | 178.1% / −9.1% | 59.5% / −10.0%（5.97） | −35.8% / −44.5% | 0.0% | 158 |
| 14 | **IWMWG60** | 默认 | 52.1% / −8.9% | 5.85 | 2.57 | 36.1% / −8.9% | 155.5% / −8.3% | 53.0% / −9.1%（5.83） | −32.6% / −40.6% | 0.0% | 156 |
| 15 | IWMWG60RVCD | 对照 | 62.9% / −10.9% | 5.79 | 2.79 | 40.9% / −9.1% | 221.3% / −10.8% | 63.7% / −10.9%（5.86） | −43.6% / −53.0% | 0.0% | 143 |
| 16 | IWMWG60RVCU | 对照 | 64.0% / −11.1% | 5.79 | 2.72 | 43.3% / −8.9% | 208.8% / −10.9% | 64.9% / −11.1%（5.86） | −43.8% / −52.4% | 0.0% | 155 |
| 17 | IWMWG60RVR | 对照 | 52.5% / −9.7% | 5.41 | 2.71 | 33.1% / −9.0% | 187.6% / −9.6% | 53.3% / −9.7%（5.48） | −42.2% / −52.9% | 0.0% | 158 |
| 18 | IWMWG60NT | 对照 | 149.2% / −28.7% | 5.20 | 2.26 | 93.7% / −28.7% | 728.3% / −25.3% | 150.0% / −28.8%（5.21） | −99.0% / −104.4% | 0.0% | 210 |
| 19 | IWMWG60F2 | 对照 | 45.3% / −8.9% | 5.06 | 2.39 | 30.8% / −8.9% | 137.8% / −7.8% | 46.1% / −9.1%（5.08） | −31.4% / −36.0% | 0.0% | 96 |
| 20 | VS15 | 历史 | 44.9% / −13.4% | 3.35 | 2.22 | 39.8% / −13.4% | 70.2% / −13.9% | 43.4% / −18.7%（2.33） | −30.3% / −50.5% | 0.0% | 516 |
| 21 | IWMWG60F1 | 候选 | 50.3% / −18.5% | 2.71 | 2.19 | 41.2% / −18.5% | 100.8% / −9.7% | 51.0% / −18.7%（2.73） | −31.0% / −38.9% | 0.0% | 172 |
| 22 | PlanC | 历史 | 38.8% / −28.9% | 1.34 | 1.89 | 29.3% / −28.9% | 93.7% / −6.0% | 39.1% / −29.8%（1.31） | −24.0% / −72.1% | 0.0% | 328 |
<!-- overview:end -->

- **窗口**：以 `scripts/spec.py` 为准。IS 2020-12-01 → 2025-09-24，OOS 2025-09-25 → 2026-09-23，全段 = 两段相连；各段都从 $25k 起步，$1M 一列只作参考（IWMW 系在 $1M 不可执行，见下）。
- **同跌 3% / 12%（IS）**：IS 内每个周一、周四、周五收盘，假设标的立刻同跌 3% / 12%，在场仓位的到期内在价值（不抵扣已收权利金）占前一日权益的最坏值。这是到期公式，不是回测，门槛改变不了它；真实尾部看这一列。
- **状态**：默认 = 实盘用的档；可选 = 用户可换的候选；候选 = 新评估、状态待用户定；历史 = 演进路上的代表档，只作参照。状态由用户定。
- **IWMW 系的全段数字偏低是因为窗口**：IWM 周二到期 2024-04-23 才挂牌，此前无单可开。按挂牌起或含 2022 的替身流比较，见下一节；全程替身流与挂牌前替身见[长窗口检验](#长窗口检验替身流全程与挂牌前替身115)。

## 默认档 IWMWG60：IWM 周末溢价 + 已实现波动门槛

代码 [strategy/iwmw.py](strategy/iwmw.py)（`VARIANTS["IWMWG60"]`），机制在 [scripts/plugin/weekday.py](scripts/plugin/weekday.py)。

**做什么**：周五卖 IWM 周二到期的 put 价差，收周末那两天定价偏高的时间价值；张数由尾部预算 c 决定。IWM 自己最近 60 天实际动得太大时（熊市）周五不开。

| 项 | 做法 |
|---|---|
| 主力 iwm_fri2_d25_w2 | 周五 13:30 → 周二到期，短腿 Δ0.25，长腿低 2% × 远期；占已了结盈利约 90% |
| 补充 iwm_mon1_d25_w2 | 周一 13:30 → 周二到期，同 Δ、同宽度，用周五单剩下的预算 |
| 定仓（c = 0.5） | 尾部预算：IWM 同跌 2 / 3 / 4 / 4.7 / 6 / 8 / 10 / 12% 时，在场仓位的到期亏损 ≤ c × min(1, √(跌幅 / 12%)) × 权益。实际卡在 3–4% 两档，所以每个周末押上（价差全亏时）的权益 ≈ c / 2 = 25% |
| 周五门槛 | 前一交易日 IWM 60 日已实现波动 < 26% 才开（`Tier.rv_gate = (60, 0.26)`），不查 VIX、VIX / VIX3M、FOMC |
| 周一门槛 | 前一交易日 VIX ≤ 30，持有期内没有 FOMC |
| 日历 | 到期跨长假不开（周一休市的长周末周五、周五休市的周末都不开） |
| 开仓 | 限价单：中间价 + 0.5 × (对手价 − 中间价)，挂到 13:59，没成交就不开 |
| 出场 | 收盘平仓成本 ≥ 4 × 权利金（亏 3 倍）就整组平；到期日 15:50 远期在两行权价之间或离短腿 < 0.25% 时只买回短腿，其余持有到期 |
| 只做 IWM | 周二到期挂牌（2024-04-23）前不开，不用 RUTW 补位 |

**成绩**（$25k，c = 0.5）：

| | 挂牌起（2024-04-19 →） | OOS | 2022-01-03 至今（挂牌前用替身流） | 2022 真实最差一周 | 同跌 3% / 12%（IS） |
|---|---|---|---|---|---|
| **IWMWG60** | 172.5% / −8.9% / 19.4 | 155.5% / −8.3% | 104.7% / −10.8% / 9.7 | −8.8% | −33% / −41% |
| IWMW（原门槛） | 174.9% / −8.4% / 20.9 | 127.3% / −8.3% | 98.7% / −32.2% / 3.1 | −25.4%（2022-06-10） | −33% / −41% |

- **替身流**：IWM 周二到期挂牌前，iwm_fri2 改开 IWM 自己的周五 → 周一（同一选腿规则、真实报价，`Tier.alt`），用来看 2022 熊市。它只持有 1 个交易日、没有周一单，平常年份本来就少赚约一半。
- **为什么换门槛**：现行门槛挡不住 2022-06-10。那天 VIX 26.1 ≤ 30、VIX / VIX3M 0.93 < 1 都放行，周五 CPI 爆表、周一 IWM 再跌 4.7%，c = 0.5 一个周末亏掉权益 25%。IWM 的实际波动当时已到 30%，比 S&P 的 VIX 高，按 VIX 定价的权利金不够赔。换成看 IWM 自己的 60 日实际波动后，2022 那类持续高波动的熊市基本不开，同一个 c 下真实回撤约降到 1/3；挂牌起年化只少约 2 个百分点。
- **按官方硬规矩，IWMWG60 对 IWMW 不算进步**（全段 Calmar 5.85 对 6.29，T146）：硬规矩只看全段，好处全在挂牌前的 2022，窗口看不到。用户按对熊市的风险偏好选它做默认档。
- **各年 1/1 → 9/23 同期**：2024 +108%、2025 +98%、2026 +98%（IWMW 是 +107% / +127% / +85%）。2025 年 4 月关税冲击后 RV 偏高，挡掉了几个赚钱的周五；2026 年反过来。

**风险上限 c**（完整表 c = 0.05–1.0 见 [#97 记录 17](https://github.com/silverwolfxai/i/issues/97#issuecomment-6145052351)，脚本 `sellput/explore/i97/c_table.py`）：

| c | 每个周末押上 | 同跌 3% / 12% | 2022 至今 年化 / 回撤 | 挂牌起 年化 / 回撤 |
|---|---|---|---|---|
| 0.20 | 10% | −12% / −15% | 32.6% / −4.3% | 47.2% / −3.5% |
| 0.30 | 15% | −19% / −23% | 53.8% / −6.6% | 80.7% / −5.4% |
| 0.40 | 20% | −25% / −33% | 78.3% / −8.6% | 122.3% / −7.2% |
| **0.50（默认）** | 25% | −33% / −41% | 105.9% / −10.7% | 172.5% / −8.9% |

这张表的"2022 至今"按全段替身流净值截取，和上面单独从 2022 年 $25k 起跑的数字差约 1 个百分点。年化、回撤都近似按 c 线性放大。门槛管不了平静期的突然崩盘：c = 0.5 时 IWM 一次同跌 12%，在场仓位约亏权益的 41%。

**要知道**：
- **只有一个熊市**：好处全来自 2022。阈值 26% 是看过 2022 之后选的；2024–26 的大亏（2026-05-15、08-14、09-11、2025-12-26）都在平静期，没有门槛能挡（283 个单因子都试过，[#97 记录 13](https://github.com/silverwolfxai/i/issues/97#issuecomment-6144389367)、[16](https://github.com/silverwolfxai/i/issues/97#issuecomment-6144967828)）。
- **容量**：权益约 $15 万时周五单张数就超过开仓那一分钟两腿的最优一档挂单量（中位 77 张），按不超过短腿当天成交量 10% 约 $5.4 万；固定 $1M 时约是最优一档的 7 倍，从 $1M 复利后 29 倍（[IWM.md 9](IWM.md#9-能放多少钱容量与尾部风险)，#121 第 7 轮）；$25k 限价单要穿过 1 个价位才算成交时挂牌起约 135%。实盘先用 `sellput/explore/i97/paper.py` 出单与对账（[#97 记录 9](https://github.com/silverwolfxai/i/issues/97#issuecomment-6141337171)）。
- **抽样区间**：挂牌起只有 2.4 年牛市，按 4 周分块自助抽样，IWMW 挂牌起年化 90% 区间 131%–223%。
- **规则细节都试过**：开仓时点 10:00–15:30（13:30 最好）、长周末 / 半天市（IWMWC 变差）、分段让价、没成交补单、周一单设上限、挂牌前改周四开，都不如现行（[#97 记录 5–11、16](https://github.com/silverwolfxai/i/issues/97)）。
- 全程复盘：[IWMW 独立评审笔记](../.agents/notes/implemented/testing/2026-10-13-iwmw-independent-review-c-and-rv-gate.md)。

## 长窗口检验：替身流全程与挂牌前替身（#115）

IWM 期权数据 2020-01 起齐全，但周一到期 2021-10-18、周二到期 2024-04-23 才挂牌，所以替身流从 2021-10-15 那个周五起才有单。代码 [strategy/iwmw.py](strategy/iwmw.py)，过程见 [#115](https://github.com/exusiai-team/i/issues/115)。

| 变体 | 做法 | 全段 | 周一到期起（2021-10-15 →） | 挂牌前（→ 2024-04-18） | 挂牌起（2024-04-19 →） |
|---|---|---|---|---|---|
| IWMWG60F1 | 全程只开 iwm_fri1（周五 → 周一），其余同 IWMWG60 | 50.3% / −18.5% / 2.71 | 61.5% / −18.5% / 3.32 | 56.4% / −10.7% / 5.28 | 66.9% / −18.5% / 3.61 |
| IWMWG60FB | 挂牌前开替身 iwm_fri1，挂牌后照 IWMWG60（`Tier.alt`） | 84.4% / −10.7% / 7.89 | 105.5% / −10.7% / 9.86 | 55.3% / −10.7% / 5.17 | 174.6% / −9.1% / 19.3 |
| IWMWG60 | 默认档，挂牌前不开 | 52.1% / −8.9% / 5.85 | 63.8% / −8.9% / 7.16 | 不开 | 172.1% / −8.9% / 19.3 |

逐年（年收益 / 年内回撤）：

| 年 | IWMWG60F1 | IWMWG60FB | IWMWG60 |
|---|---|---|---|
| 2021（10 月起） | +16.0% / −0.9% | +16.0% / −0.9% | 0 |
| 2022 | +28.8% / −4.8% | +28.8% / −4.8% | 0 |
| 2023 | +63.7% / −10.7% | +60.8% / −10.7% | 0 |
| 2024 | +71.5% / −18.5% | +184.6% / −8.3% | +124.4% / −8.4% |
| 2025 | +36.9% / −15.6% | +159.5% / −9.1% | +158.2% / −8.9% |
| 2026（→ 9/23） | +85.8% / −9.0% | +97.8% / −8.4% | +97.4% / −8.3% |

- **周末溢价在长样本上稳健**：全程替身流每年都赚，172 笔里亏 19 笔，单笔中位 +2.0% 权益。2022 熊市几乎不开（RV 门槛挡掉，全年只开 9 笔，+28.8%）。2023 年震荡市（区域银行、8–10 月回调）回撤 −10.7%。
- **F1 回撤更深是结构问题，不是市况**：F1 最大的 8 笔亏损里，有 7 笔周末 IWMWG60 同一周反而赚钱。例如 2024-08-05，F1 −18.2%，周五 → 周二 +1.5%。原因有两个：周一到期正好在恐慌收盘结算；周五 → 周二多一天权利金，还吃到周二的小幅反弹（2021-10 起 IS 里周末跌超 1% 的 29 次，周二平均 +0.41%、62% 收涨）。
- **IWMWG60FB 按硬规矩算进步**（对 IWMWG60，换回 20 天后 Calmar 9.30 对 5.85；$1M、去最好一笔 / 一周、逐年 7 / 7 都成立；IS 配对 DSR 0.85，T152）。但它挂牌后和 IWMWG60 是同一个策略（OOS 完全相同），好处全在 IWMWG60 原本空仓的 2021-10 → 2024-04。**实盘上两者没有差别**，它的用处是把 IWMWG60 的成绩延长到含 2022 的 5 年。
  - 26% 的 RV 阈值是看过 2022 之后选的，所以 2022 那段偏乐观。不设 RV 门槛的同一结构 IWMWF1 在 2022 回撤 −32.8%（2022-06-10 那个周末）。
  - 2023-06-30 那笔 F1 开了、FB 没开：替身流沿用原流 iwm_fri2 的日历判断，7/4 周二休市，原流跨长假，于是不开。
- **周二到期挂牌前，替身流已是能开到的最好结构**：周五 → 周三持有到期多扛两天方向风险，2023 年回撤 −37%；周五 → 周三在周二收盘平，按对手价平两条腿的成本吃光了权利金（见已否方向）。

## 其它上榜档

| 档 | 状态 | 代码 | 是什么、为什么留着 |
|---|---|---|---|
| IWMW | 可选 | [iwmw.py](strategy/iwmw.py) | IWMWG60 去掉 RV 门槛、周五照查 VIX ≤ 30、VIX / VIX3M < 1、FOMC。挂牌起 Calmar 更高（20.9 对 19.4），但 2022 那类熊市一个周末亏 c / 2（[#41 记录 86](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138816205)） |
| VS15M5XRS3IM1W2 | 历史 | [vs15.py](strategy/vs15.py) | #41 的最终档、IWMW 的母档：多两条 SPY 流和 iwm_mon2、混合尾部情景、按波动定仓。全段更高只因 2024 以前有 SPY 流可开；挂牌起 173.3% / −8.4%，与 IWMW 几乎相同，同跌 12% 更深（−50% 对 −41%）（[#41 记录 78–79](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117732501)） |
| VS15 | 历史 | [vs15.py](strategy/vs15.py) | 2026-10-13 前的默认档：L 系选法 + SPY 周五 → 周二，按波动反向定仓，市价开仓、2 倍停损（[笔记](../.agents/notes/implemented/feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md)） |
| PlanC | 历史 | [planc.py](strategy/planc.py) | 最早的 IWM 周末价差：周五 → 周一 + 周一 → 周二，0.20Δ、宽 8%、每笔 70%，不设尾部预算（[笔记](../.agents/notes/implemented/feature/2026-09-26-weekend-put-spread-iwm.md)） |

演进：PlanC（周末溢价确实存在，但不设尾部预算，回撤 −29%）→ L / V / VS 系（多流、按波动定仓、尾部预算；VS15 默认）→ #41 第 16–35 轮（限价开仓、3 倍停损、只做 IWM、iwm_mon1 改窄 → VS15M5XRS3IM1W2）→ IWMW（清理到只剩 IWM 周末溢价）→ IWMWG60（周五门槛改看 IWM 已实现波动）。其余变体（VS / V / L / I / R / E 系、SOXL、B4G / C80G、各种 M5 / S3 / MID / XR 组合）都被上面某一档覆盖或比不过，不再列出；代码仍在 `strategy/`，`python -m scripts evaluate <名字>` 可重跑。已否方向里标 † 的行，变体与它专用的机制已从代码删除（2026-10-23），要重开从 git `8ae5518` 取回。

**换到其它标的**：同一条规则按 20 日波动之比换算到 SPY、QQQ，三者都有周二到期的共同段里 SPYW 120.7% / −16.2%、QQQW 84.6% / −18.6%，都不如 IWMW。见 [RESULT2.md](RESULT2.md)。

## 现行做法

框架与 IWMW 系的通用做法，是策略设定，不是规矩，新策略可以改。细则写在各策略文件和 `scripts/plugin/weekday.py` 的 docstring 里。

| 项 | 现行做法 |
|---|---|
| 期权数据 | ThetaData 真实盘口。期权 EOD 2020-01 起（Value，`data/extra/option_eod/` 等 hive 分区）；IWM、SPY 1 分钟 NBBO 2020-01 起。框架只把策略要的时刻的整条链缓存到 `scripts/_cache/minute/`。覆盖以 `data/` 为准 |
| 标的与指数日线 | yfinance 日线（hive `yf_daily`）；有拆股的标的按 `download/yfdata.py` 的 `SPLITS` 还原成当时的真实成交价 |
| 开仓时点 | IWM 流 13:30，用该分钟截至当时的最后有效报价选腿；门槛与已实现波动用前一交易日收盘值 |
| 挂牌缺口 | IWM 周一 / 周三到期 2021-10、周二到期 2024-04 才挂牌。只做 IWM 的档（`Tier.fill = False`）挂牌前不开；`Tier.alt` 可改开替身流，只用于看 2022 |
| 定仓 | 张数 = 比例 × 上一交易日收盘权益 ÷ 每组最大亏损，再受尾部预算 c 削（IWMW 系几乎总被尾部预算卡住）；在场最大亏损合计 ≤ 权益 |
| 到期 | 框架按标的到期日收盘价的内在价值现金交割。策略在到期日 15:50 看平价远期，在两行权价之间或离短腿 < 0.25% 时只买回短腿 |
| 成交 | 市价单按下单时刻对手价，限价单逐分钟真实报价的对手价净价触及限价才成交；佣金 $0.65 / 张 / 腿 |
| 不模拟 | 提前行权；盘后大跌把价外短腿推进价内后的行权（2023 年起只有 2025-04-02 一次，约 −5% 到 −8% 权益）；闲置现金利息 |

## 已否方向

写明"`scripts` 框架"或带 #41 / #97 记录号的行是本框架的判定；其余是旧链（口径 U / L、slip 0.5）下的判定，重开前先在 `IB2/scripts` 框架下重跑。详情见笔记。

| 方向 | 结论 | 笔记 |
|---|---|---|
| 远价外窄 spread、QQQ / SOXX、参考价口径 | 维持 | [安全边际研究](../.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md) |
| SOXL spread 的入场过滤、到期、止盈、长腿、止损、价外下限、到期阶梯 | 维持 | [spread 账户回测](../.agents/notes/implemented/feature/2026-09-26-soxl-put-credit-spread-account-backtest.md)、[spread vs CSP 与定稿](../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md) |
| 按"每轮赚 2%"加仓、Kelly、一轮结束再开下一轮 | 维持 | [按每轮 2% 加仓（否决）](../.agents/notes/rejected/feature/2026-09-26-put-spread-size-for-2pct-per-round-compounding.md) |
| 合成期权延长历史、TQQQ 分散 | 维持 | [spread vs CSP 与定稿](../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md) |
| 周末 spread 的其他开平仓日、其他标的、IV 过滤、窄翼、FOMC / CPI 过滤、长历史压力测试 | 维持 | [周末 put spread](../.agents/notes/implemented/feature/2026-09-26-weekend-put-spread-iwm.md) |
| SOXL 当周 + 下周分仓、止损与 Δ / VRP 平仓、第二道门槛、W2、深短腿、每天可开 | 维持 | [SOXL 开平仓日与周五快轮](../.agents/notes/implemented/feature/2026-09-27-soxl-spread-entry-exit-friday-round.md) |
| SPX 30 天价差、尾部对冲、VIX 期权、日历价差、财报 IV 挤压、GLD / TLT、全样本选权重 | 维持 | [IWM/SPY 按星期几价差组合](../.agents/notes/implemented/feature/2026-09-28-iwm-spy-weekday-put-spread-tiers.md) |
| A/B 的止盈 30%–90%、按剩余天数止盈、止损、Δ / σ 距离平仓、权利金厚度门槛、VIX9D、半仓、按 −4.7% 尾部换结构 | 维持 | [开平仓门槛](../.agents/notes/implemented/feature/2026-09-28-weekday-spread-entry-exit-thresholds.md) |
| call 价差 / 铁鹰、EEM / SLV / XLE / GLD / TLT 周末、在尾部约束下联合重配 28 条流、CPI 规则 | call / 铁鹰、ETF 周末、CPI 维持 | [FOMC 规则与档位倍数](../.agents/notes/implemented/feature/2026-09-28-weekday-spread-fomc-and-sizing.md) |
| 周末 / 周一预算分给 SPY、QQQ，平日加仓，压成本 | 维持 | [广泛性检验与 alpha 账本](../.agents/notes/implemented/feature/2026-09-28-weekday-spread-generality-and-alpha-ledger.md) |
| 按"贵不贵"逐笔调仓、周末日历 / 对角、直接放大 A4 当进取档 | 维持 | [C 中间档](../.agents/notes/implemented/feature/2026-09-28-weekday-spread-weekend-heavy-tier-c.md) |
| B2 之后：删 SPY 周四流挪预算、换翼、旧仓亏损时减新单、0.15 / 0.30Δ 短腿分层、旧仓亏损时加仓、占用上限；B3 之上的趋势 / VIX / 期限结构 / 已实现波动 / 月度到期 / 月末因素倾斜、预算按效率排序或等比例分摊 | 维持 | [B2 后续探索（否决）](../.agents/notes/rejected/feature/2026-09-28-b2-capital-granularity-and-tail-budget.md)、[B3 持仓尾部预算](../.agents/notes/implemented/feature/2026-09-29-b3-book-tail-budget.md) |
| B3 之后：按隐含波动缩放的尾部情景、期权偏斜 / 期限 / put-call IV 差 / 当日涨跌 / 跳空 / IWM-SPY 相关等因素、QQQ 与 SPY 宽 4% 周末流、QQQ 周一流、周五价外保护 put、8% 宽并入 4% 宽；B4 之后：周一 / 周五 / 周四再加吃余量的流、iwm_fri2 周一平仓、按星期几放大、平滑或滞后权益定仓、削减 iwm_mon2 | 维持 | [B4 周五→周二吃预算余量](../.agents/notes/implemented/feature/2026-09-29-b4-iwm-fri2-leftover-budget.md) |
| B4/B4X 之后：IWM 局部选腿（相邻行权价净收入 / 风险择优）、多日流（`iwm_fri2`、SPY 旧仓）按组合状态提前平仓或替换、整数取整 / 连续松弛上界、同日新单换抢额度顺序、周五买入周度 IWM 保护 put（DTE 10–25 天、价外 7% / 10%）、盘中路线 | 维持 | [B7 会计纠错与前沿重测](../.agents/notes/implemented/testing/2026-09-29-b7-ledger-audit-and-frontier-retest.md) |
| 同日重审（同账户定仓）：保护 put 4 结构 × 4 预算（0.25%–2%；只占额度 / 计入尾部账本 P5 / 再加浅跌上限 P5s）、旧仓替换 G6、旧仓净持有价值、当日新单 MILP 联合分配（J1、加浅跌护栏的 J1s、账本级浅跌上限 J3） | 维持 | [B7 会计纠错与前沿重测](../.agents/notes/implemented/testing/2026-09-29-b7-ledger-audit-and-frontier-retest.md) |
| 跳出卖 put 的多收益源（预注册）：跨资产趋势 M1、短周期急跌回归 M3、ETF 配对回归 M2、条件买波动 M5；B4/B4X 固定拿出 10% / 20% 给新模块 | 维持 | [多收益源第一轮](../.agents/notes/implemented/testing/2026-09-30-multi-engine-round1-harness-and-results.md) |
| B4 叠加层：微型期货 delta 对冲、周二开盘到周四开盘用空闲现金持 SPY / 风险平价篮子 | 维持 | [B4 叠加层探索（否决）](../.agents/notes/rejected/feature/2026-09-30-b4-overlays-delta-hedge-and-midweek-sleeve.md) |
| B4 空闲日条件流：急跌回补 put 价差、月末 put 价差、月末且只在周二 / 周三 | 维持 | [空闲日条件流（否决）](../.agents/notes/rejected/feature/2026-09-30-b4-idle-day-conditional-streams.md) |
| 跳出 B4 框架：卖 IWM 周末 put 价差 + 买同到期 SPY / QQQ put（周末方差溢价价差），并盘点跳出框架的方向（call / 铁鹰、非权益周末、个股、SPXW、日历、VIX、联合重配、ETF 模块、对冲、条件流） | 维持 | [跳出 B4 框架（否决）](../.agents/notes/rejected/feature/2026-09-30-outside-b4-weekend-vrp-spread-and-design-map.md) |
| 新周末标的 IBIT / RUTW（ThetaData EOD）：IBIT 周末期权买卖两边与做 IWM 对冲；RUTW 代替 IWM 做周五→周一、周一→周三 | 维持 | [新周末标的 IBIT / RUTW（否决）](../.agents/notes/rejected/feature/2026-09-30-new-weekend-underlyings-ibit-rutw.md) |
| R1 稳健性（邻域评分）：平滑的期限结构门槛（斜坡 / 两段式）、尾部预算按比例分摊、B4 整体 × 0.9 / 1.1、其他行权价阶梯形状（0.20 / 0.25Δ、0.15 / 0.20Δ、宽度阶梯）、阶梯不加细网格上限 | 维持 | [R1 稳健性体检](../.agents/notes/implemented/testing/2026-10-05-r1-robustness-audit-neighbourhood-score.md)、[B4L](../.agents/notes/implemented/feature/2026-10-05-b4l-strike-ladder-robust-tier.md) |
| R2（事先定选法）：B4 尾部预算按"内在价值 + 价差市值"计、按邻域目标重选 B4 权重、C 的结构放进 B4 的细网格上限、有 iwm_fri2 之后重调 B4 的底仓倍数、C / A 加填充流 | 维持 | [R2 轮否决项](../.agents/notes/rejected/feature/2026-10-05-r2-net-budget-reweight-c-structure.md)、[A5](../.agents/notes/implemented/feature/2026-10-05-a5-iwm-fri2-filler-on-a.md) |
| 跨标的验证之后：FOMC 规则只管 h ≤ 2、持有期含 CPI 不开、C × 1.24 替代 B4、按 σ 定宽度或按跨标的改 Δ、GLD / TLT / SLV 与 7 只大型股的一 / 三 / 五到期周期权 | FOMC 只管 h ≤ 2、CPI 维持 | [跨标的验证与周二到期缺口](../.agents/notes/implemented/testing/2026-10-05-ab-cross-asset-robustness-tuesday-gap.md) |
| 到期与平仓（IBKR 规则）：到期任其交割、次日开盘清掉、整单平的旧规则、开更远到期提前平、多日流按状态动态平仓（日历 / 事件 / 线性 / 树 / VRP）、按 VIX / 已实现波动 / 报价缩放的到期带 | 维持 MIN_0.25% | [IBKR 到期处理](../.agents/notes/implemented/feature/2026-10-05-ibkr-expiry-handling-short-buyback.md)、[动态平仓与动态到期带](../.agents/notes/rejected/feature/2026-10-05-dynamic-state-exit-and-expiry-band.md) |
| B4G / C80G 之后（事先定选法）：周一→周二降权后整体 × k 补年化、只收紧周一尾部上限、把周一预算挪给周一→周三 | 维持 | [B4G / C80G](../.agents/notes/implemented/feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md) |
| 开仓择时（2026-10-08）：在 ^RUT 长历史（2006-07 → 2023-05，期权回测没用过，前后两半都要成立）上扫 VIX、VIX/VIX3M、VIX9D/VIX、VVIX、SKEW、前 1 / 5 日涨跌、20 日均线偏离、已实现 / 隐含波动、VIX 1 / 5 日变化（88 格）与 CPI 日——按隐含波动归一化后没有一个稳定预测跳空；"VIX 高不开"只对 % 跌幅成立，期权样本里高 VIX 的周反而全组最赚（最差一笔为正）；CPI 窗口 2006–2014 尾部更浅、2015–2023 更深 | U 下做的 | [唯一口径与开仓精选](../.agents/notes/implemented/testing/2026-10-08-unified-basis-and-entry-selection.md) |
| 闲置现金按 IBKR 规则计息（2026-10-08；K1 利息进权益加仓、K1s 不加仓、K2 全额按 ^IRX、K3 利率 −2pp，另加本金 × 1.01 安慰剂） | K1s 三档都过三关 | [闲置现金利息](../.agents/notes/implemented/testing/2026-10-08-u3-idle-cash-interest.md) |
| CPI 公布后一天卖 put 价差（2026-10-08；公布当天收盘开、次日到期，0.20Δ / 宽 4%，SPY 或 IWM + RUTW 补位，单笔 2% / 4% / 6% 排最后；另测 FOMC 会后一天） | 维持 | [CPI 后一天（否决）](../.agents/notes/rejected/feature/2026-10-08-post-cpi-day-put-spread-stream.md) |
| 周末风险拆两个时点开（2026-10-08；iwm_fri1_w4 的 25% / 50% 挪给周四收盘开、周一到期的 iwm_thu2_w4，同 0.20Δ / 宽 4%，总风险不变） | 维持 | [周四 / 周五拆开开仓（否决）](../.agents/notes/rejected/feature/2026-10-08-split-weekend-entry-thu-fri.md) |
| 1-min 盘口回测（IWM 流） | 已做 | [盘中分钟报价检验](../.agents/notes/implemented/testing/2026-10-09-intraday-minute-quote-timing.md) |
| 长 EOD 上改进 R 系（2026-10-09，向前滚动判）：停损 1 / 1.5 / 3 倍、每个开仓位 2 个结构、扩网格单独用、回撤 > 10% 半仓、按 VIX 定仓、200 日均线、新旧档各半、资金效率打分不分级 | 维持 | [在长 EOD 上继续改进](../.agents/notes/implemented/testing/2026-10-09-long-eod-refine.md) |
| 完整 L 执行上的选法与集成（2026-10-09，`intraday/s16_lsel.py`）：只平均 L 选法各折选择（E_L）、三种选法平均后再 × 1.5 / 2 | L 下做的 | [L 系重选与 E1](../.agents/notes/implemented/feature/2026-10-09-l-tiers-full-l-reselect.md) |
| L 系按波动定仓（2026-10-09，`intraday/s18_invvol.py`）：当天新单 × clip(τ / X, 0.5, 1.5 或 2.0)，X = 前一交易日 VIX 或 IWM、SPY 20 日已实现波动，τ = 训练段中位数 | 已实现波动、上限 1.5 收为 V 系 | [V 系：按波动反向定仓](../.agents/notes/implemented/feature/2026-10-09-v-tiers-inverse-vol-sizing.md) |
| V 系定仓的三种细化（2026-10-09，`intraday/s19_vsel.py`–`s21_tsover.py`）：选档里带定仓重选、换波动估计（10 / 60 日、max(5, 20 日)、EWMA，训练段挑）、VIX / VIX3M 倒挂再减仓 | 维持 V 系 | [V 系定仓细化（否决）](../.agents/notes/rejected/feature/2026-10-09-v-tiers-sizing-refinements.md) |
| 选档加 SPY 周五→周二开仓位（2026-10-09，`intraday/s22_sf2.py`）：`u_long_select` 的 `sf2` 变体重选，比 V 系 | 收为 VS1 / VS15 | [VS 系：加 SPY 周五→周二开仓位](../.agents/notes/implemented/feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md) |
| 持有到期的流同到期加卖 call 价差（铁鹰，2026-10-09，`intraday/s23_condor.py`）：Δc 0.10–0.25、宽 1%，风险按铁鹰真实最大亏损，训练段挑 Δc | 不收 | [铁鹰 call 翼（否决）](../.agents/notes/rejected/feature/2026-10-09-iron-condor-call-wing.md) |
| 选档爬山目标改成去掉最好一年（2026-10-09，`intraday/s24_trim.py`，`U_VARIANT=...+sf2+trim`） | 不收 | [选档去掉最好一年（否决）](../.agents/notes/rejected/feature/2026-10-09-selection-trim-best-year.md) |
| 平静时按波动放宽小跌情境的尾部上限（2026-10-09，`intraday/s25_capvol.py`，`unified.run(cap_scale=...)`） | 按事先定的标准不收，用户决定仍收为 VSC15 / VC2 | [尾部上限随波动放宽（标准判否）](../.agents/notes/rejected/feature/2026-10-09-vol-scaled-tail-caps.md)、[VSC15 / VC2](../.agents/notes/implemented/feature/2026-10-09-vsc-vc-tiers-vol-scaled-tail-caps.md) |
| VSC15 量化评审（2026-10-09，[#41](https://github.com/silverwolfxai/i/issues/41)，`intraday/s27_vsc15_audit.py`）：双重杠杆、尾部上限实际卡点、增量来源、权利金厚度、slip 敏感性、实盘额度顺序 | 口径修正，不是新变体 | [额度顺序对齐实盘](../.agents/notes/implemented/bug-fix/2026-10-09-l-basis-quota-order-follows-entry-time.md) |
| VIX 灾难停损（2026-10-10，旧链 L 口径，`intraday/e9_stops.py`）：VS15 的多天流（spy_fri2 除外）去掉收盘 2 倍停损，改成开仓日之后、到期前某天 15:50–15:55 VIX > 30 就整组平。起初看着更好（$1M 全段 Calmar 4.09 → 5.19），修正 iq 分钟缓存的数据缺口后 VS15 $25k 4.78 → 3.40、$1M 3.49 → 2.67；样本内唯一一次实际改变结果的触发（2024-08-05）是误报 | 维持收盘 2 倍停损 | [VS15 VIX 灾难停损（否决）](../.agents/notes/rejected/feature/2026-10-10-vs15-vix-disaster-stop.md) |
| VIX 停损推到 7 个现行档（L1 / L2 / V1 / V15 / V2 / VS1 / VS15，2026-10-10，旧链 L 口径，`intraday/e19_decide.py`），并从 VS1 / VS15 去掉 iwm_mon1_d25_w8：同一次数据缺口修正后，$1M 下 7 档全段 Calmar 都更低；去掉 iwm_mon1 让 VS1 两种本金都变差，两项都撤回。去掉它的理由本是开平都按买卖价成交时每 1 美元风险只剩 0.17%、RUTW 补位期合计亏 | 维持收盘 2 倍停损，保留 iwm_mon1 | [VIX 停损推到 7 档并去掉 iwm_mon1（否决）](../.agents/notes/rejected/feature/2026-10-10-vix-stop-all-tiers-drop-iwm-mon1.md) |
| 用 Section 1256 指数期权（SPXW / RUTW，60% 长期 + 40% 短期、混合约 26.8%，税后约多 1.16 倍；现金结算、欧式）替代 ETF 流（2026-10-10，旧链，`intraday/e20_index.py`，15:50 按当时的链配对选腿，事先登记：IS 配对均值比 R ≥ 0.86（slip 0.5 / 1.0）、OOS R ≥ 0.86、全段最差一笔不深 10pp）：spy_fri2 过（119 / 44 笔，IS R 1.02 / 1.02、OOS 1.05，最差一笔 −28.9% 对 −24.9%；去掉指数比 ETF 好得最多的一笔后 IS 0.995 / 0.988、OOS 1.03，税前持平、税后约多 15%）；spy_fri5 不收（IS R 0.94 / 0.89 < 1，且 $1M 下只开得出约 4 张 SPXW）；spy_thu6 不过（OOS 两边都亏）；iwm_fri2 换 RUTW 不过（OOS R 只有 0.73，RUTW 点差绝对值大、IWM 按买回短腿处理的几笔 RUTW 按收盘结算更差）；iwm_mon2 换 RUTW 不过（IS R 0.64 / −0.56）。XSP 没有分钟报价，未测 | 只有 spy_fri2 在大账户（SPXW 张数 ≥ 10，取整损失 ≤ 10%）换 SPXW，$25k 永远开 SPY；`scripts` 框架的回测仍按 SPY 成交；其余维持 ETF。IRA 等免税账户没有税务收益 | [配对暴露的数据缺口](../.agents/notes/implemented/bug-fix/2026-10-10-intraday-cache-deep-itm-put-band.md)（本行的数字是修正后重跑的） |
| 反向罗素配对：卖 RUTW 有限风险 put spread、买配比 IWM put | 维持 | [同因子保护、反向配对与盘中数据依赖](../.agents/notes/implemented/testing/2026-09-29-same-index-hedge-and-intraday-data-gate.md) |
| IWM 卖方搭配同到期 RUTW put（同罗素因子保护，h = 0.5 / 1） | 维持 | [同因子保护与盘中数据依赖](../.agents/notes/implemented/testing/2026-09-29-same-index-hedge-and-intraday-data-gate.md) |
| 盘中开仓改限价单的其余变体（2026-10-10，`scripts` 框架，[#41 记录 37](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100488895)）：中间价不追 VS15M0（年化 43.1% 低于 VS15，不算进步）；中间价追 VS15M0C（3.52）、让一半追 VS15M5C（3.45）算进步但 Calmar 低于 VS15M5，不进榜 | M5 进榜 | [#41 记录 37](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100488895) |
| 新框架下删 SPY 周四流（2026-10-10，`scripts` 框架，旧链 B2 时已否，按对手价成交是新机制所以重开）：市价版 VS15X（2.79）/ VS15XR（2.86）对 VS15（3.35）回撤加深到 −17.0%，不算进步 | 限价版 VS15M5X / XR 算进步进榜 | [#41 记录 41](https://github.com/silverwolfxai/i/issues/41#issuecomment-6101249215) |
| 新框架下不设收盘停损（2026-10-10，`scripts` 框架）：VS15NS（1.93）/ VS15M5NS（2.43）年化更高但回撤翻倍到 −26.5% / −23.2%，不算进步 | 放宽到 3 倍（S3）进榜 | [#41 记录 43](https://github.com/silverwolfxai/i/issues/41#issuecomment-6102016583) |
| † 停损按最大亏损的 50% / 75%（VS15M5W50 / W75，2026-10-10）：收盘时从未触发，逐笔等于不设停损，回撤 −23.2%，不算进步 | 中间价触发（MID）进榜 | [#41 记录 47](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103234538) |
| 中间价触发 × 停损 3 倍（VS15M5MIDS3，2026-10-10）：对 VS15M5MID（4.26 vs 4.69）与 VS15M5S3（4.42）都不算进步，两者重叠 | 维持 MID / S3 分开 | [#41 记录 49](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103410677) |
| iwm_fri2 加宽到 3% / 4%（对手价成交下重开，2026-10-11）：VS15F3（2.98）/ F4（2.73）对 VS15、VS15M5F3（3.53）/ F4（3.20）对 VS15M5，年化少 5–12pp、回撤不变，都不算进步 | 维持宽 2% | [#41 记录 51](https://github.com/silverwolfxai/i/issues/41#issuecomment-6104196106) |
| † IWM 限价单挂到 15:00（VS15M5T15 / VS1M5T15，2026-10-11）：IS 不变，OOS 因 2026-08-28 那笔成交而变差，Calmar 3.71 / 3.07，不算进步 | 维持挂到 13:59 | [#41 记录 53](https://github.com/silverwolfxai/i/issues/41#issuecomment-6104936491) |
| † IWM / SPY 流换成现金交割的迷你指数期权 MRUT / XSP（2026-10-11，`Tier.index`）：VS15IXR（只换 IWM → MRUT）20.7% / −51.8% / 0.40 对 VS15，压力日盘口付到两倍宽度（2024-08-05 一笔 −$25k）、平常日子边际也较薄、21% 的单张数超过盘口量，不算进步；现金交割省掉到期买回的上限六年只约 $4k（IWM 持有到收盘反而更差），XSP 三个变体（VS15IXS / VS15IX / VS15MIDIX）因此未跑 | 维持 ETF 期权 | [#41 记录 56](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108186307) |
| † 权利金厚度的动态开仓门槛（2026-10-11，`Tier.thin`）：cw 低于该流之前候选的 1/3 分位就不开（VS15PT、VS15MIDPT），1/4 分位作邻域（VS15PT25）。全段年化 47.5% / 50.0% / 45.0%，但回撤加深到 −15.7% / −15.7% / −15.3%，Calmar 3.03 / 3.19 / 2.94，都不算进步；OOS 98.7% / −6.6%，IS 年化反而降到 35.6%（VS15 39.8%），领先全部来自 OOS。另：到期前夜按 σ 距离整组平仓的逐笔反事实（只做诊断）全段少赚约 $77k | 维持不设 | [#41 记录 58](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108444836)、[记录 59](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108718306) |
| † 跨日尾部预算预留（2026-10-11，`Tier.reserve`）：周四的单算尾部预算时先扣掉一笔按周五 iwm_fri2 最近一次几何放大的虚拟仓位（VS15RF / VS15MIDRF 全额，VS15RF50 一半作邻域）。VS15RF 49.5% / −17.0% / 2.92、VS15MIDRF 53.1% / −17.0% / 3.12、VS15RF50 43.7% / −17.0% / 2.57，都不算进步。IS 段 RF 更好（40.1% / −12.0% vs 39.8% / −13.4%），但 spy_thu6 几乎被挤掉（154 → 27 笔）、iwm_fri2 张数放大约 1.8 倍，OOS 2026-08 那串周二走坏的 iwm_fri2 把回撤加深到 −17%；一半预留在 IS 反而更差（36.3% / −16.3%），比例脆弱。另：spy_thu6 全段净亏 −$6.7k 是 IS +$11.5k、OOS −$18.1k，IS 里它是赚钱的分散 | 维持按开仓时刻先后 | [#41 记录 60](https://github.com/silverwolfxai/i/issues/41#issuecomment-6110616361)、记录 61 |
| † 到期日（周二）盘中条件停损（2026-10-11，`Tier.xstop` + 框架 `stop` 单）：到期日 09:45–15:49 每分钟看收盘停损那条线，触发那一分钟按对手价整组平（VS15XE 对手价触发、VS15MIDXE 中间价触发、VS15XE3 倍数 3 作邻域）。全段 34.1% / −27.0% / 1.27、32.7% / −27.1% / 1.20、36.5% / −20.1% / 1.81，年化更低、回撤更深，都不算进步。触发的 16 笔里 13 笔抱着更好（IS 9 笔里 8 笔），到期日盘中路径多半回头，停损卖在当天低点；回撤加深在 2025-01 → 05 | 维持 15:50 只买回短腿 | [#41 记录 63](https://github.com/silverwolfxai/i/issues/41#issuecomment-6112593238)、[记录 64](https://github.com/silverwolfxai/i/issues/41#issuecomment-6113043768) |
| † iwm_fri2 按到期日拆到周二 + 周三（2026-10-11，新流 `iwm_fri3_d25_w2`，同一刻开仓、同 Δ / 宽度）：VS15W50 / VS15MIDW50 对半、VS15W33 三分之一作邻域、VS15W100 全挪周三作拆解。全段 40.3% / −26.5% / 1.52、40.6% / −26.2% / 1.55、42.7% / −20.2% / 2.11、39.1% / −37.6% / 1.04，都不算进步。两半同跌情景下的到期亏损形状相同，周五尾部上限先被周二那半吃掉（张数仍是原档的 77%），2024-04 后周三那半约 100 周只开出 31 周，分散没有发生；回撤来自 2024-04 以前周二到期还没挂牌时多出来的周三单（99 笔净 +$2.6k、亏损合计 −$52.8k）。两半都开的周相关 IS 0.26 / OOS 0.72 | 维持只开周二 | [#41 记录 66](https://github.com/silverwolfxai/i/issues/41#issuecomment-6114552886)、[记录 67](https://github.com/silverwolfxai/i/issues/41#issuecomment-6114803069) |
| 限价开仓的成交确认（2026-10-12，框架 `Order.confirm`）：穿价 1 tick（VS15M5P1）、连续 2 分钟（VS15M5H2）。全段 39.6% / −11.8% / 3.34、39.3% / −12.1% / 3.26，对 VS15M5 都不算进步：成交 503 → 410 / 415 笔，漏掉的多是赚钱的主力单。起因（"利润来自开仓边际"）是第 30 轮拆解的符号错误，本行只作成交模型的敏感性检验 | 维持第一次触价即成交；M5 是否可用要靠实盘小额成交率 | [#41 记录 72](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117149828)、[笔记](../.agents/notes/implemented/testing/2026-10-12-limit-entry-confirmation.md) |
| † 周一的 IWM 流改在上午开（2026-10-12，`Tier.at`）：iwm_mon1_d25_w8 / iwm_mon2_d10_w8 改 09:45（VS15AM、VS15MIDAM）、10:30 作邻域（VS15AM1030），iwm_fri2 换成周一 09:45 → 周二作拆解（VS15F2AM）。全段 45.2% / −16.5% / 2.74、48.0% / −15.6% / 3.08、44.4% / −16.1% / 2.75、25.2% / −15.7% / 1.60，都不算进步。IS 里周一上午的"衰减"有四分之三是方向（IS 周一上午 IWM 68% 在涨），上午新卖的单吃不到，还多扛当天的跌势（2025-03-03、03-10、07-07）；F2AM 说明扛周末的那段仓位不能省 | 维持 13:30 | [#41 记录 73](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117193412)、[记录 74](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117421600) |
| 挂牌前用 IWM 周五到期 + 周二收盘提前买回替代周二到期（2026-10-12，第 36 轮只研究，`sellput/explore/r36/early_exit.py`）：每周按 Δ0.25 / 宽 2% 开 1 组，2024-04 以前损益 ÷ 宽度 −0.4%（按中间价平 +0.3%）、残差 −1.5%；2024-04 以后也只有 1.1%，现行周二到期 7.7% / 6.5%（IS / OOS）。周末溢价只在周末后马上到期的期权上，7 天期到周二还剩大半时间价值，提前平又多过一次价差；持有到下周五（残差 +0.2% / +0.9%）也一样，收益几乎全是方向。没有机制，不登记回测变体 | 维持挂牌前不开 | [#41 记录 81](https://github.com/silverwolfxai/i/issues/41#issuecomment-6118020083) |
| 纯 IWM：VS15M5XRS3IM1W2 再去掉两条 SPY 流（2026-10-12，VS15M5XRS3IM1W2O，第 35 轮只报）：全段 54.3% / −8.3% / 6.51，不算进步，差距全在 2024-04 以前（IWM 周二到期没挂牌，纯 IWM 一年 1.7%）；OOS 130.2% / −8.2% 更好，2024-04-22 起切段 175.3% / −8.3% 对 174.2% / −8.4%，挂牌后两条 SPY 流基本中性 | 要不要去 SPY 由用户定 | [#41 记录 80](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117832955) |
| iwm_mon1 改窄但保留 RUTW 补位（2026-10-12，VS15M5XRS3M1W2，第 34 轮拆解）：64.9% / −10.2% / 6.34 对 VS15M5XRS3，不算进步；多出的 2 笔 RUTW 周一单（2021-11-29、2024-04-01，各 1 张）合计 −$3.0k，回撤因此加深。只做 IWM 的同一改动（VS15M5XRS3IM1W2）算进步 | 只做 IWM，不用 RUTW 补位 | [#41 记录 78](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117732501)、[记录 79](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117787963) |
| 周一两条 IWM 流改窄（2026-10-12，新流 `iwm_mon1_d25_w4`、`iwm_mon2_d10_w2` / `w4`）：宽 8% → 2%（VS15MW2、VS15MIDMW2）、→ 4% 作邻域（VS15MW4）、只改 iwm_mon1 作拆解（VS15M1W2）。全段 45.0% / −18.4% / 2.45、47.3% / −18.4% / 2.57、45.0% / −15.9% / 2.84、46.2% / −17.0% / 2.72，都不算进步。依据是逐周单位价差的测量（每单位尾部预算收的溢价宽 2% 是宽 8% 的 2.6–2.8 倍，记录 75）：iwm_mon1 改窄在 IWM 周二到期挂牌后确实多赚（IS $4.3k → $8.5k、OOS $10.1k → $15.7k），但回撤出在 2021-10 → 2022-12 与 2024-04-02 的 RUTW 补位单（窄价差一跌亏满宽度），iwm_mon2 改窄更差；测量区间没覆盖补位那段 | 维持宽 8% | [#41 记录 76](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117478562)、[记录 77](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117509035) |
| IWM 周二到期挂牌前，iwm_fri2 改开 IWM 自己的周五 → 周一（2026-10-13，`Tier.alt`，VS15M5XRS3IM1W2FB 主变体、VS15M1W2IFB 套档）：全段 82.4% / −32.0% / 2.57、58.5% / −40.0% / 1.46，不算进步。挂牌前周五的尾部预算在 2022-11 以前整段空着（RUTW 补位整数张开不出来），替身流挂牌前 95 笔 +$39.5k，但 2022-06-10 那个周末（门槛挡不住）亏掉权益的 24.6%，成为最大回撤段 | 维持挂牌前不开 | [#41 记录 82](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138242901)、[记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| iwm_fri2 / iwm_mon1 / spy_fri2 的 Δ 与宽度，按"实际卡住的尾部预算"测（2026-10-13，`sellput/explore/r37/budget_unit.py`，只研究）：iwm_fri2 的 Δ0.20 / 0.25 / 0.30 × 宽 1% / 1.5% / 2% 九格，每单位预算的收益最大差 0.3%/笔、配对 t 都在 ±1.5 以内；宽 1% 在 IWM 跌 2–3% 时就亏满，占的是更低一档的上限，记录 75 的"窄的单位溢价高"被分级上限抵消 | 结构饱和，维持 Δ0.25 / 宽 2% | [#41 记录 82](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138242901) |
| 去掉前一交易日的 VIX / 期限结构门槛（2026-10-13，只查不登记）：2024-04 起被门槛挡掉的 iwm_fri2 10 周、iwm_mon1 8 周全部赚钱（每单位预算 4.1% / 3.8%，多是急跌后的反弹），但 2022 年同一门槛挡掉的 iwm_fri1 9 周平均 −2.45%、最差 −26.5%；门槛的价值随行情变，现行档样本里没有熊市 | 维持门槛 | [#41 记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| 周二到周四的空闲预算（2026-10-13，`sellput/explore/r37/midweek.py`，只研究）：IWM 五个平日开仓位按 Δ0.25 / 宽 2% 逐周测，每单位实际预算只有周二 → 周三的残差 IS / OOS / 2022 都为正（每笔 0.47% / 0.79% / 0.44%，t < 2，年化夏普 0.7–1.6，最差 −25%），其余在 0 附近或为负；iwm_fri2 是 2.28% / 1.89% | 维持平日不开 | [#41 记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| 在现行最优档上重测 VSC（平静时放宽小跌上限，2026-10-13，VS15M5XRS3IM1W2C）：71.1% / −9.1% / 7.81 对 66.5% / −8.4% / 7.96，不算进步；IS 单独成立（59.6% / −8.2% 对 56.0% / −8.4%），回撤加深在 OOS 2026-08 / 09 的 iwm_fri2（08-14 中间段 270 张 −$30.2k、09-11 平静段 301 张 −$23.2k，上限都被放宽了）。逐周测量：iwm_fri2 每单位实际预算的收益平静周最低（IS 1.40% / OOS 0.90%，大亏都在这段）、高波动周最高（3.11% / 2.61%），放宽平静周等于把预算加给最薄的那段；反方向（高波动时放宽）在 2022 年用 iwm_fri1 代替时不成立，不登记。套档 VS15M1W2IC 过了硬规矩，见上 | 维持不放宽 | [#41 记录 84](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138384323)、[记录 85](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138414943) |
| † IWMW 的日历精细化（2026-10-13，`Tier.cal`，IWMWC）：周一休市的长周末周五 → 周二也开、周五休市改周四开到下周二、半天市 12:30 开 / 12:59 挂到 / 12:50 到期检查。全段 53.8% / −14.7% / 3.67 对 IWMW 52.7% / −8.4% / 6.29，年化略高、回撤深一倍多，不算进步；IS 单独不成立。变差来自长周末周五 → 周二（IS 6 次、OOS 4 次合计 +$2.3k，2024-08-30 与 2026-01-16 两笔各亏风险的 50% / 41%；只隔 1 个交易日，权利金 / 宽度 0.08–0.09 比平常周五 0.10–0.11 更薄，不是预期的更厚）。周五休市改周四开 3 次全赚、半天市开仓 1 次赚（另 1 次限价没成交），IS 各只有 1 次，只报不判；去掉长周末的拆解 55.8% / −8.4% / 6.66 是看过结果后拆的 | 维持跳过长周末与周五休市的周末；周四开 + 半天市要另开一轮、事先登记 | [#97 记录 6](https://github.com/silverwolfxai/i/issues/97#issuecomment-6140809743) |
| † IWMW 限价开仓分段让价（2026-10-13，`Tier.entry_steps`）：IWMWS 先挂中间价 13:30–13:44、没成交按 13:45 的报价挂 k = 0.5 到 13:59；IWMWS3 三段（中间价 → 0.25 → 0.5）作邻域。全段 48.8% / −8.8% / 5.55、44.5% / −17.2% / 2.59 对 IWMW 52.7% / −8.4% / 6.29，都不算进步。按 IWMW 的张数只算成交价：中间价成交的 66 笔共多收 $4.7k，第一段没成交、改价后按走掉的报价成交的 28 笔少收 $8.2k；改价还改变了哪些周末开得出来（IWMWS3 多开 2026-08-28 一笔 −$27.1k，IWMWS 漏掉 2026-08-07 / 08-21 两笔共 +$11.3k）。开仓边际（成交相对中间价约 0.3% 风险）太小，改价换来的是逆向选择 | 维持中间价 + 0.5 × 半个价差、挂到 13:59 | [#97 记录 11](https://github.com/silverwolfxai/i/issues/97#issuecomment-6141758965) |
| 新支付结构与信用信息：卖一买二 put 反向价差、原价差加上行 call、HYG/TLT 与 XLF/SPY 残差信号（只用 2023-06 前数据训练） | 维持 | [第二轮研究与费用对齐](../.agents/notes/implemented/testing/2026-09-29-payoff-shapes-credit-information-round2.md) |
| 周二到期挂牌前改开 IWM 周五 → 周三（2026-10-23，`scripts` 框架，[#115](https://github.com/exusiai-team/i/issues/115)，流 `iwm_fri3_d25_w2`；与 [#41 记录 66–67](https://github.com/silverwolfxai/i/issues/41#issuecomment-6114552886) 的“把 iwm_fri2 拆到周二 + 周三”不同，这里是全程替代周五 → 周一）：IWMWG60F3 持有到期 50.0% / −37.2% / 1.34，多扛周一、周二两天的方向风险，2023 年回撤 −37%；IWMWG60F3H 周二收盘整组平（`Tier.hold = 2`）29.6% / −18.0% / 1.64，115 笔周二平仓合计只赚 +$8k，按对手价平两条腿的成本吃光了权利金（与第 36 轮“周二收盘提前买回”的结论一致）。对 IWMWG60F1 都不算进步（T150、T151） | 维持挂牌前用周五 → 周一 | [#115](https://github.com/exusiai-team/i/issues/115) |
| 全程替身流不设 RV 门槛（2026-10-23，`scripts` 框架，IWMWF1：周五照查 VIX ≤ 30、VIX / VIX3M < 1）：45.5% / −32.8% / 1.39 对 IWMWG60F1 2.71，回撤全在 2022-06-10 那个周末；长样本上 RV 门槛仍有用，但阈值是看过 2022 之后选的（T149） | 维持 RV 门槛 | [#115](https://github.com/exusiai-team/i/issues/115) |
| gamma wall / GEX 改进 IWMWG60（2026-11-01，`scripts` 框架研究变体，[#121](https://github.com/exusiai-team/i/issues/121)）：碰 put 墙再卖、正 gamma 区墙托底、往磁心等、按当天到期 gamma 挑时刻；短腿躲墙下（PWB / PWBP）；负 / 正 gamma 减加仓（GXN / GXP）、put / call 持仓比高减仓（PDPCH） | 维持（13:30、Δ0.25 / 宽 2%、c = 0.5 不改）；GXP 形式过硬规矩但收益全是杠杆、选周只来自 1 次刀刃事件 | [gamma wall / GEX 否决](../.agents/notes/rejected/feature/2026-11-01-iwmwg60-gamma-wall-gex.md) |
| IWMWG60 满仓与减亏（2026-11-02，`scripts` 框架 + 真实报价逐笔核算，[#121](https://github.com/exusiai-team/i/issues/121)）：满仓 FULL（去尾部预算、比例 1）375% / −33.8% / 11.11 形式过硬规矩但同跌 3% −130%、容量不可执行；周一收盘按 σ 距离平仓、周一收盘有条件 IWM 股票对冲、周一 13:30 止盈或"处境不妙"就平、周一流改 15:50 卖、按状态改开周一到期、满仓下降 Δ / 加宽、按开仓特征剔除，全部负贡献或无信号；尾部上限跟 RV20 走（`Tier.cap_rv`，IWMWG60RV / RVT / FBRV，T158–T160）回撤来自 2024-08-05、不算进步；跨标的分散（IWM / SPY 相关 0.39）在相同年化下最差连续 4 周更差；亏损扎堆后缩手（周收益自相关 −0.007） | 维持 c = 0.5；按波动阶段分配预算的 IWMWG60RVC / FBRVC 算进步（T161、T163），见 IWM.md 6.4 | [IWM.md](IWM.md) 第 6 节 |
| 把 RVC 拆细（2026-11-02，`scripts` 框架，[#121](https://github.com/exusiai-team/i/issues/121)）：阶段倍数只乘周五上限（`Tier.cap_phase_days`，IWMWG60RVC5 / FBRVC5，T164–T165）年化低于 RVC、同跌 3% 仍 −44%；低且回落的周五改用 Δ0.20 不减半（`Tier.calm_delta`，IWMWG60RVCD / FBRVCD，T166–T167），临近到期时短腿只远约 0.3%、张数却到 2.7 倍，2026-07-13 估值回撤 −10.9%，FBRVCD 过硬规矩只因 FB 原有回撤盖住了同一事件；RVC 邻域网格（T168）τ 换 0.16 / 0.21 在 IWMWG60 上 6 点全不成立，进步来自几笔大亏恰好被分到减半一边；不依赖绝对阈值的两种阶段度量（相对 RV60 二分 `Tier.phase_ref`，IWMWG60RVR / FBRVR，T169–T171；连续倍数，T172）在 IWMWG60 上都只在个别点成立；与 c 统一放大的同杠杆前沿比（T173），挂牌后 21 点只有 5 点回撤更浅，RVC ≈ c × 1.1；对同年化的 c 放大对照档正式判定（T174–T176），FBRVC / FBRVR 换回 20 天不成立，RVC 领先 0.2–0.3 个百分点、配对置信度 0.20；按星期几分开定上限（周一 c × 0.5–1、周五 c × 1–1.2，`Tier.caps`，T177）16 点全在同杠杆前沿下方 | 维持 c = 0.5；RVC / FBRVC 只作参考、不建议换默认档；按波动阶段定仓不再重开，除非挂牌后样本显著变长 | [IWM.md](IWM.md) 6.4–6.6 |
| 只开周五 → 周二、不开周一流（2026-11-02，`scripts` 框架，IWMWG60F2，T178）：45.3% / −8.9% / 5.06 对 IWMWG60 52.1% / −8.9% / 5.85，回撤不变、年化少 6.8 个百分点；OOS 137.8% / −7.8% 对 155.5% / −8.3%，同跌 3% / 12%（IS）−31% / −36% 对 −33% / −41%。少掉的是周五缺席时周一流独占额度的那部分收益（IWM.md 2.3 规律 6） | 保留周一流；F2 只作对照，实盘想简化成一周一笔时用它 | [#121](https://github.com/exusiai-team/i/issues/121) |
| IWMWG60 第 7 轮诊断（2026-11-04，真实报价逐笔核算，不是框架变体）：持有期内有 CPI / PPI / 非农就不开（满仓 11 笔大亏 0 笔撞上 CPI / PPI，撞上的单反而更好）；周五被 RV 门槛挡住那周周一流也不开（9 笔 7 赚、+12.6% 权益，只有一段行情）；长周末补开周五 → 周三（周三收盘均值 −0.2%）；逐步让价口径下重排 Δ × 宽度与 c（排序不变） | 维持；实盘加到期日 15:59 二次检查（IWM.md 8.3） | [IWM.md 3.3、3.5、5.4](IWM.md) |
| 长腿换更晚到期（2026-11-04，#121 第 9 轮，真实报价逐笔核算）：对角（同一行权价换周三 / 周四 / 下周五 / 下周一，短腿到期日 15:59 卖回）长腿净成本多 2–8 bp，每组最大亏损的收益每格都更低（周五 → 周二、周三 OOS t −5.6）；同行权价日历单独做 t ≤ 1.5，叠在竖价差上只缓冲到期在短腿下方 0.3–0.8% 的亏损，最大两笔（收在短腿下方 1.2%）没缓冲，均值 / 标准差不更好 | 否，长腿维持同到期 | [IWM.md 5.5](IWM.md) |
| 按期限结构里的"隐含周末天数"择周（2026-11-04，#121 第 8 轮，真实报价逐日核算）：W =（周末 + 周一隐含远期方差）/（周二的）− 1，与超额的相关只是波动水平，按平值波动标准化后 Spearman IS −0.01、OOS 0.01 | 否，不做门槛。溢价来源见 IWM.md 2.5：周五 13:30 的短端方差比 1.7–1.8，其它日子 1.1–1.4 | [IWM.md 2.5](IWM.md) |
