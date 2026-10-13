# IB2 策略结果汇总

口径与怎么算进步见 [AGENTS.md](AGENTS.md)，代码与命令见 [scripts/README.md](scripts/README.md)，过程在各 issue。默认档 **VS15**（用户指定）。

## 总览（按全段 Calmar 排）

全部 23 档都在 `IB2/scripts` 框架下回测（[#62](https://github.com/silverwolfxai/i/issues/62)）：真实报价、市价单按对手价成交、整数张，到期按标的收盘价的内在价值现金交割。
本表由 `python -m scripts evaluate` 写入 `scripts/results.csv` 后生成（`python -m scripts result` 只按 csv 重写本表），不手改。

<!-- overview:start -->
| # | 策略 | 状态 | 全段年化 / 回撤 | 全段 Calmar | 全段 Sharpe | IS 年化 / 回撤 | OOS 年化 / 回撤 | $1M 全段年化 / 回撤（Calmar） | 同跌 3% / 12%（IS） | 退回 EOD 成交 | 成交笔数 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **VS15M5XRS3IM1W2** | 可选 | 66.5% / −8.4% | 7.96 | 3.08 | 56.0% / −8.4% | 123.6% / −8.3% | 67.9% / −8.4%（8.10） | −32.1% / −49.9% | 0.0% | 372 |
| 2 | VS15M5XRS3IM1W4 | 对照 | 64.7% / −8.2% | 7.90 | 3.08 | 54.3% / −8.2% | 118.8% / −7.9% | 66.0% / −8.4%（7.87） | −31.4% / −49.0% | 0.0% | 372 |
| 3 | VS15M5XRS3I | 对照 | 62.9% / −8.2% | 7.68 | 3.04 | 52.8% / −8.2% | 115.8% / −7.7% | 64.2% / −8.4%（7.67） | −31.4% / −47.3% | 0.0% | 383 |
| 4 | **VS15M5XRS3** | 可选 | 63.3% / −8.3% | 7.64 | 3.06 | 53.3% / −8.3% | 115.8% / −7.7% | 62.5% / −8.4%（7.45） | −31.8% / −47.2% | 0.0% | 377 |
| 5 | **VS15M5XS3** | 可选 | 62.0% / −8.3% | 7.47 | 3.03 | 52.0% / −8.3% | 114.9% / −7.7% | 61.8% / −8.4%（7.39） | −31.9% / −50.2% | 0.0% | 358 |
| 6 | VS15M5XRS3IM1W2O | 对照 | 54.3% / −8.3% | 6.51 | 2.73 | 41.6% / −8.0% | 130.2% / −8.2% | 55.1% / −8.4%（6.57） | −30.9% / −50.2% | 0.0% | 262 |
| 7 | VS15M5XRS3M1W2 | 对照 | 64.9% / −10.2% | 6.34 | 3.00 | 54.1% / −10.2% | 123.6% / −8.3% | 64.0% / −11.1%（5.77） | −31.3% / −50.4% | 0.0% | 377 |
| 8 | **VS1M5S3** | 可选 | 37.9% / −6.5% | 5.86 | 2.78 | 32.6% / −6.5% | 71.5% / −5.4% | 36.4% / −13.8%（2.64） | −22.4% / −35.8% | 0.0% | 430 |
| 9 | VS15M5MID | 对照 | 52.7% / −11.3% | 4.69 | 2.62 | 46.0% / −11.3% | 90.6% / −8.3% | 50.3% / −16.8%（2.99） | −29.4% / −50.3% | 0.0% | 500 |
| 10 | VS15M5XR | 对照 | 53.9% / −12.0% | 4.49 | 3.03 | 42.7% / −12.0% | 115.8% / −7.7% | 53.2% / −12.1%（4.40） | −30.4% / −47.4% | 0.0% | 364 |
| 11 | **VS15M5S3** | 可选 | 56.6% / −12.8% | 4.42 | 2.69 | 49.9% / −12.8% | 90.6% / −8.3% | 54.5% / −20.3%（2.69） | −31.9% / −53.4% | 0.0% | 507 |
| 12 | VS15M5X | 对照 | 52.6% / −11.9% | 4.40 | 2.96 | 41.5% / −11.9% | 114.9% / −7.7% | 52.5% / −12.1%（4.35） | −30.2% / −50.3% | 0.0% | 355 |
| 13 | VS15M5 | 对照 | 50.0% / −11.8% | 4.24 | 2.61 | 42.7% / −11.8% | 90.6% / −8.3% | 47.9% / −16.8%（2.85） | −29.8% / −50.3% | 0.0% | 503 |
| 14 | **VS1M5MID** | 可选 | 33.4% / −8.1% | 4.11 | 2.57 | 28.5% / −8.1% | 71.5% / −5.4% | 33.8% / −11.3%（2.98） | −22.0% / −34.7% | 0.0% | 432 |
| 15 | **VS1M5** | 可选 | 31.5% / −8.0% | 3.94 | 2.57 | 26.5% / −8.0% | 71.5% / −5.4% | 32.3% / −11.3%（2.85） | −20.8% / −34.5% | 0.0% | 427 |
| 16 | **V15M5S3** | 可选 | 53.5% / −14.6% | 3.67 | 2.40 | 47.3% / −14.6% | 86.1% / −8.5% | 50.2% / −20.9%（2.40） | −31.7% / −54.5% | 0.0% | 451 |
| 17 | **VS15MID** | 可选 | 48.0% / −13.4% | 3.57 | 2.28 | 43.4% / −13.4% | 70.2% / −13.9% | 45.7% / −18.7%（2.45） | −30.4% / −50.0% | 0.0% | 517 |
| 18 | **VS15S3** | 可选 | 52.2% / −14.7% | 3.56 | 2.37 | 47.6% / −14.7% | 70.2% / −13.9% | 50.9% / −21.7%（2.34） | −31.4% / −53.6% | 0.0% | 532 |
| 19 | **V15M5** | 可选 | 47.2% / −13.3% | 3.55 | 2.25 | 40.6% / −13.3% | 86.1% / −8.5% | 45.7% / −17.1%（2.67） | −29.0% / −51.7% | 0.0% | 447 |
| 20 | **VS15** | 默认 | 44.9% / −13.4% | 3.35 | 2.22 | 39.8% / −13.4% | 70.2% / −13.9% | 43.4% / −18.7%（2.33） | −30.3% / −50.5% | 0.0% | 516 |
| 21 | VS15M5P1 | 对照 | 39.6% / −11.8% | 3.34 | 2.23 | 34.8% / −11.8% | 62.6% / −8.4% | 37.2% / −14.8%（2.51） | −29.7% / −49.4% | 0.0% | 410 |
| 22 | VS15M5H2 | 对照 | 39.3% / −12.1% | 3.26 | 2.18 | 34.4% / −12.1% | 62.2% / −8.4% | 37.1% / −17.5%（2.12） | −29.7% / −49.9% | 0.0% | 415 |
| 23 | VSC15 | 观察 | 46.8% / −14.5% | 3.23 | 2.23 | 41.3% / −13.4% | 71.7% / −16.4% | 45.0% / −18.7%（2.41） | −31.3% / −50.5% | 0.0% | 498 |
| 24 | **VS15M1W2I** | 可选 | 47.7% / −15.0% | 3.17 | 2.28 | 41.9% / −15.0% | 80.9% / −14.2% | 48.4% / −18.7%（2.59） | −31.0% / −50.3% | 0.0% | 508 |
| 25 | **V2M5** | 可选 | 60.7% / −19.4% | 3.12 | 2.18 | 52.6% / −19.4% | 122.5% / −11.1% | 58.4% / −22.5%（2.60） | −37.5% / −67.6% | 0.0% | 506 |
| 26 | VS15MIDAM | 对照 | 48.0% / −15.6% | 3.08 | 2.23 | 42.3% / −15.6% | 78.3% / −14.0% | 45.5% / −19.8%（2.29） | −32.2% / −51.8% | 0.0% | 512 |
| 27 | V1M5 | 对照 | 29.6% / −9.8% | 3.02 | 2.24 | 24.9% / −9.8% | 76.9% / −4.3% | 30.9% / −11.7%（2.64） | −21.0% / −36.2% | 0.0% | 385 |
| 28 | VS15I | 对照 | 44.9% / −15.0% | 2.99 | 2.23 | 39.5% / −15.0% | 70.2% / −13.9% | 45.2% / −18.7%（2.41） | −30.1% / −50.3% | 0.0% | 510 |
| 29 | V1 | 对照 | 28.3% / −9.6% | 2.94 | 2.04 | 24.8% / −9.1% | 71.2% / −9.4% | 29.5% / −12.0%（2.46） | −21.0% / −36.8% | 0.0% | 409 |
| 30 | **VS1** | 可选 | 29.5% / −10.1% | 2.93 | 2.28 | 25.9% / −8.2% | 66.8% / −8.9% | 29.5% / −12.6%（2.33） | −21.2% / −34.5% | 0.0% | 435 |
| 31 | VS15MW4 | 对照 | 45.0% / −15.9% | 2.84 | 2.17 | 39.2% / −15.9% | 74.2% / −14.3% | 44.2% / −19.7%（2.24） | −30.3% / −50.1% | 0.0% | 528 |
| 32 | **V15** | 可选 | 43.7% / −15.4% | 2.84 | 2.00 | 39.3% / −15.4% | 69.3% / −14.0% | 43.8% / −18.0%（2.44） | −28.7% / −51.2% | 0.0% | 479 |
| 33 | VS15AM1030 | 对照 | 44.4% / −16.1% | 2.75 | 2.17 | 38.2% / −16.1% | 76.7% / −14.1% | 42.4% / −18.5%（2.29） | −34.3% / −50.2% | 0.0% | 521 |
| 34 | L15 | 对照 | 43.8% / −15.9% | 2.75 | 2.00 | 38.7% / −15.9% | 72.4% / −13.9% | 44.8% / −21.6%（2.08） | −29.7% / −52.1% | 0.0% | 484 |
| 35 | VS15AM | 对照 | 45.2% / −16.5% | 2.74 | 2.19 | 38.6% / −16.5% | 78.3% / −14.0% | 43.2% / −19.8%（2.18） | −34.5% / −50.3% | 0.0% | 511 |
| 36 | VS15M1W2 | 对照 | 46.2% / −17.0% | 2.72 | 2.19 | 39.5% / −17.0% | 80.9% / −14.2% | 43.7% / −18.7%（2.34） | −31.1% / −49.9% | 0.0% | 513 |
| 37 | **L1** | 可选 | 26.4% / −10.2% | 2.59 | 1.86 | 21.9% / −10.2% | 62.1% / −11.7% | 30.0% / −14.7%（2.04） | −20.4% / −36.6% | 0.0% | 393 |
| 38 | VS15MIDMW2 | 对照 | 47.3% / −18.4% | 2.57 | 2.10 | 41.3% / −18.4% | 81.1% / −14.1% | 44.4% / −20.0%（2.22） | −31.0% / −50.3% | 0.0% | 522 |
| 39 | VS15M5XRS3IM1W2FB | 对照 | 82.4% / −32.0% | 2.57 | 2.51 | 74.1% / −32.0% | 123.6% / −8.3% | 84.4% / −31.7%（2.67） | −31.9% / −50.4% | 0.0% | 424 |
| 40 | VC2 | 观察 | 59.0% / −23.9% | 2.47 | 1.96 | 54.1% / −23.9% | 94.5% / −22.8% | 59.5% / −25.7%（2.32） | −51.0% / −66.9% | 0.0% | 521 |
| 41 | VS15MW2 | 对照 | 45.0% / −18.4% | 2.45 | 2.08 | 38.5% / −18.4% | 81.1% / −14.2% | 42.2% / −20.0%（2.10） | −30.6% / −49.9% | 0.0% | 523 |
| 42 | **L2** | 可选 | 54.4% / −22.6% | 2.41 | 1.82 | 47.9% / −22.6% | 113.1% / −17.8% | 56.8% / −28.1%（2.02） | −38.8% / −65.7% | 0.0% | 509 |
| 43 | **V2** | 可选 | 54.1% / −22.8% | 2.37 | 1.89 | 49.3% / −22.8% | 101.1% / −17.5% | 55.3% / −25.0%（2.21） | −37.6% / −67.1% | 0.0% | 526 |
| 44 | VS15F2AM | 对照 | 25.2% / −15.7% | 1.60 | 1.57 | 19.3% / −15.7% | 51.6% / −5.7% | 22.2% / −22.7%（0.98） | −30.8% / −50.4% | 0.0% | 554 |
| 45 | VS15M1W2IFB | 对照 | 58.5% / −40.0% | 1.46 | 1.89 | 54.8% / −40.0% | 80.9% / −14.2% | 60.7% / −40.3%（1.51） | −31.1% / −50.4% | 0.0% | 592 |
| 46 | PlanC | 历史 | 38.8% / −28.9% | 1.34 | 1.89 | 29.3% / −28.9% | 93.7% / −6.0% | 39.1% / −29.8%（1.31） | −24.0% / −72.1% | 0.0% | 328 |
| 47 | I1 | 对照 | 22.4% / −17.9% | 1.25 | 1.84 | 18.0% / −17.9% | 48.6% / −8.6% | 18.2% / −22.7%（0.80） | −20.0% / −37.9% | 0.0% | 380 |
| 48 | E1 | 对照 | 18.9% / −15.9% | 1.19 | 1.92 | 16.2% / −15.9% | 28.3% / −4.6% | 14.1% / −21.6%（0.65） | −16.9% / −38.3% | 0.0% | 1225 |
| 49 | B4G | 历史 | 76.4% / −64.8% | 1.18 | 1.64 | 57.9% / −64.8% | 222.2% / −9.4% | 67.1% / −63.6%（1.05） | −50.3% / −86.0% | 0.0% | 1190 |
| 50 | I2 | 对照 | 34.2% / −29.5% | 1.16 | 1.56 | 27.5% / −29.5% | 85.5% / −9.9% | 25.1% / −35.2%（0.71） | −37.1% / −70.2% | 0.0% | 413 |
| 51 | C80G | 历史 | 47.9% / −47.4% | 1.01 | 1.55 | 37.8% / −47.4% | 108.4% / −7.5% | 44.2% / −50.1%（0.88） | −40.3% / −58.3% | 0.0% | 691 |
| 52 | I15 | 对照 | 28.5% / −29.7% | 0.96 | 1.56 | 23.2% / −29.7% | 73.0% / −8.8% | 24.0% / −31.5%（0.76） | −28.3% / −63.5% | 0.0% | 390 |
| 53 | B4XG | 历史 | 70.4% / −73.6% | 0.96 | 1.46 | 53.1% / −73.6% | 193.6% / −10.4% | 70.6% / −68.5%（1.03） | −66.8% / −95.0% | 0.0% | 1146 |
| 54 | SOXLCW1 | 历史 | 46.2% / −50.4% | 0.92 | 1.12 | 38.7% / −50.4% | 59.6% / −14.7% | 48.2% / −51.4%（0.94） | −98.4% / −120.2% | 0.0% | 215 |
| 55 | R1 | 对照 | 16.9% / −19.4% | 0.87 | 1.60 | 13.4% / −19.4% | 41.0% / −4.9% | 13.1% / −23.4%（0.56） | −19.3% / −49.6% | 0.0% | 444 |
| 56 | R2 | 对照 | 24.3% / −34.6% | 0.70 | 1.24 | 17.8% / −34.6% | 66.8% / −9.9% | 19.4% / −36.9%（0.52） | −34.9% / −72.7% | 0.0% | 434 |
| 57 | R15 | 对照 | 20.4% / −30.6% | 0.67 | 1.31 | 15.6% / −30.6% | 47.3% / −7.4% | 16.2% / −33.1%（0.49） | −28.0% / −69.1% | 0.0% | 439 |
| 58 | SOXLF | 历史 | 19.6% / −33.4% | 0.59 | 0.86 | 17.7% / −33.4% | 9.9% / −7.2% | 20.7% / −34.2%（0.61） | −65.5% / −72.1% | 0.0% | 110 |
<!-- overview:end -->

- **窗口**：以 `scripts/spec.py` 为准。IS 2020-12-01 → 2025-09-24（选参），OOS 2025-09-25 → 2026-09-23，全段 = 两段相连；各段都从 $25k 起步，$1M 一列只作参考。
- **同跌 3% / 12%（IS）**：IS 内每个周一、周四、周五收盘，标的同跌 3% / 12% 时在场仓位的到期内在价值（不抵扣已收权利金）占前一日权益的最坏值。
  - IWM、RUTW 用 IWM 的跌幅，SPY 用 SPY 的；SOXL 两档是 SOXL 自己跌。
  - 样本错过了 2020-03，回撤远浅于这一列，真实尾部看这一列。
  - SOXL 两档的在场上限只在开仓时查，权益缩水后在场风险会超过上限，所以这一列会低于 −100%。
- **状态**：默认 = 实盘在跑；可选 = 用户可换的候选；对照 = 留作比较；观察 = 用户退回、只报；历史 = 旧档，只作参照。状态由用户定，迁到新框架时沿用旧榜的状态，没有按新数字改。
- **读榜要知道**：
  - 2026-10-12 硬规矩加了"换回 10 天"（AGENTS.md 五.1）：把新方案相对对照领先最多、落后最多的各 10 天都换回对照当天的收益，原硬规矩仍要成立。#41 第 16–24 轮进榜的 16 档按原配对重判：11 档通过、仍为"可选"；VS15M5、V1M5、VS15M5X、VS15M5XR、VS15M5MID 不过，改为"对照"（例如 VS15M5 换回后年化 46.0% 高于 VS15 的 44.9%，但回撤 −15.8% 更深、Calmar 2.91 更低）。VS15MID 只是勉强通过（换回后年化 45.0% vs 44.9%、回撤相同）。下面各条是当时的判定，留作历史（[#41 记录 71](https://github.com/silverwolfxai/i/issues/41#issuecomment-6116023230)）。
  - 新框架按对手价成交，比旧链"按中间价让 1/4 个价差"（slip 0.5）贵，各档年化比[旧链](#旧链总览历史对照)低 10–25pp，回撤变化不大。
  - R 系、I 系掉得最多：它们的比例重押在宽价差、薄权利金的流上（spy_thu6_d20_w16、iwm_fri1_d25_w20 的权利金只有最大亏损的 1–2%），按对手价成交时两条腿的价差吃掉大半权利金。
  - 收益集中：VS / V / L 各档 iwm_fri2_d25_w2 一条流占已了结盈利的 84–87%，旧档 iwm_fri1_w4 占 67–75%。
  - 几个判定在新框架下翻了（[#62 记录 11](https://github.com/silverwolfxai/i/issues/62#issuecomment-6098635036)）：VC2 对 V2 算进步；VSC15 对 VS15、V15 对 L15、V2 对 L2、VS1 对 V1 不算进步。换不换档由用户定。
  - VS15M5 对 VS15 的领先约一半来自没成交的一笔（2026-08-28 iwm_fri2，按市价成交会亏 $17.8k，落在 OOS）；460 笔两边都成交的单里只有 127 笔价格更好，平均每张多收 $0.63。没成交时改按市价补单（VS15M5C）只比 VS15 高 1pp（[#41 记录 37](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100488895)）。
  - 同样的限价开仓套到 VS1 / V15 / V1 / V2 都算进步，但四档也都跳过了 2026-08-28 那一笔，不是独立证据；只看 IS 段（不含这一笔），5 个 M5 档里 4 个算进步（V1M5 不算），年化只多 0.2–3.4pp。M5 各档的领先要按 IS 的幅度打折看（[#41 记录 39](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100775004)）。
  - VS15M5X / VS15M5XR（删 SPY 周四流）全段领先全部来自 OOS：只看 IS 段两个都不算进步（年化 41.5% / 42.7% vs 42.7%，Calmar 3.47 / 3.55 vs 3.62）。同样删法在市价版（VS15X / XR）回撤加深到 −17%，周四流实际在限制 iwm_fri2 的仓位（[#41 记录 41](https://github.com/silverwolfxai/i/issues/41#issuecomment-6101249215)）。
  - VS15S3 / VS15M5S3（收盘停损从 2 倍放宽到 3 倍）的领先全部来自 IS（IS 配对置信度 0.95），OOS 与原档完全相同（那一年没有停损落在 2–3 倍之间），尚未经样本外检验；尾部情景略深（同跌 12% −54% / −53% vs −51% / −50%）（[#41 记录 43](https://github.com/silverwolfxai/i/issues/41#issuecomment-6102016583)）。
  - VS15M5XS3 / VS15M5XRS3（M5 + 删周四流 + 停损 3 倍）对两个母档都算进步，回撤 −8.3%；但回撤改善主要来自 2025-01-27、2025-02-03 两个周一急跌、周二反弹的 iwm_fri2（2 倍权利金停损在薄权利金的单上只相当于宽度的 ~20%），OOS 的优势全部来自删周四流。VS1M5S3、V15M5S3 在 $1M 下 Calmar 反而更低（[#41 记录 45](https://github.com/silverwolfxai/i/issues/41#issuecomment-6102505078)）。
  - VS15M5MID（停损仍是 2 倍权利金，但用中间价判断是否触发）是停损系列里唯一 $1M 与尾部情景都不更差的版本；领先同样全部来自 IS，OOS 与原档相同（[#41 记录 47](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103234538)）。
  - 中间价触发停损（MID）在 VS15 / VS15M5 / VS1M5 三档都算进步、$1M 也成立；VS15MID 是对默认档最小的改动（流、比例、开仓都不变，全段 +3.0pp、回撤相同）。MID 与 S3 叠加是重叠（[#41 记录 49](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103410677)）。
  - M5 各档在 OOS 的领先几乎全部来自 2026-08-28 那笔没成交：IWM 限价单多挂到 15:00，那笔在 14:26 成交（VS15M5 −$20.7k），OOS 回撤回到 −14%；IS 段完全不变，所以 IS 的价格改善是真的（[#41 记录 53](https://github.com/silverwolfxai/i/issues/41#issuecomment-6104936491)）。
  - 亏损单的样子（[#41 记录 58](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108444836)、[记录 59](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108718306)）：iwm_fri2 的大亏多半不是周末跳空，而是到期日（周二）盘中从短腿上方 0.3–0.7% 走到下方，15:50 买回短腿。提前到"到期前夜"收盘整组平掉，每个距离分组都更差（全段少赚约 $77k），出场门槛不是解法。按开仓时权利金厚度（对手价权利金 ÷ 宽度）看，薄的单在 OOS 亏得多，但 IS 几乎不差，做成门槛（VS15PT）只是 OOS 好看。
  - 只做 IWM（2026-10-12 用户定，名字带 I）：VS15M5XRS3 的 RUTW 补位全段只成交 1 笔（$25k 起步、整数张开不出 RUTW），去掉后 VS15M5XRS3I 62.9% / −8.2% / 7.68，几乎不变；VS15I 只少 2021 年一笔 $339，回撤却从 −13.4% 变成 −15.0%，是整数张路径分叉的噪声。在 VS15M5XRS3I 上把 iwm_mon1 改窄到 2%（VS15M5XRS3IM1W2）算进步：66.5% / −8.4% / 7.96，换回 10 天、IS 单独、OOS、$1M、7 / 7 年都成立，按占权益算领先全部落在 iwm_mon1（IS +9.6pp、OOS +2.8pp），iwm_fri2 两边相同；代价是同跌 12% −49.9%（原 −47.3%）、新档最大回撤段是 2026-07-06 那笔 iwm_mon1（−$26.4k，07-03 休市、周末没有 iwm_fri2 在场，周一预算全给了它）（[#41 记录 78](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117732501)、[记录 79](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117787963)）。
  - 现行最优档 VS15M5XRS3IM1W2 的回撤 −8.4% 不代表熊市：IWM 周二到期 2024-04 才挂牌，它在 2021–2022 两年几乎没有仓位（年末权益 $24.8k → $25.6k），尾部预算在整个样本里从没被打满过。挂牌前改开 IWM 自己的周五 → 周一（VS15M5XRS3IM1W2FB），年化 82.4%，7 / 7 年不差，但 2022-06-10 一个周末亏掉权益的 24.6%，回撤 −32.0%。同跌 12% 一列（−49.9%）才是它的真实尾部（[#41 记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403)）。
  - 选法变体看过 OOS 那一年，已试 600 多个变体（[`trials.csv`](trials.csv)）。按 N = 634 打折后，21 组对比的 DSR 都不到 0.95（最高是 VS15 对 VS1 的 0.71）。

## 各档是什么

按星期几开仓的 put 价差各档共用 [scripts/plugin/weekday.py](scripts/plugin/weekday.py) 的机制，`strategy/` 下的文件只给参数（流、比例、尾部上限、定仓）。

| 档 | 代码 | 是什么 | 笔记 |
|---|---|---|---|
| VS15 / VS1 | [vs15.py](strategy/vs15.py) | L 系选法多一个 SPY 周五→周二开仓位后重选，再按波动反向定仓；VS15 = VS1 × 1.5 | [笔记](../.agents/notes/implemented/feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md) |
| VS15M5 / VS1M5 / V15M5 / V1M5 / V2M5 | [vs15.py](strategy/vs15.py)、[v.py](strategy/v.py) | 原档不变，盘中开仓改限价单：限价 = 中间价 + 0.5 × (对手价 − 中间价)，挂到 IWM 13:59 / SPY 15:59，没成交就不开（`Tier.entry`） | [#41 记录 37](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100488895)、[记录 39](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100775004) |
| VS15M5X / VS15M5XR | [vs15.py](strategy/vs15.py) | VS15M5 删掉 SPY 周四流 spy_thu6_d40_w16；XR 把它的额度按比例分给其余五条流（总额度不变） | [#41 记录 41](https://github.com/silverwolfxai/i/issues/41#issuecomment-6101249215) |
| VS15S3 / VS15M5S3 / VS1M5S3 / V15M5S3 / VS15M5XS3 / VS15M5XRS3 | [vs15.py](strategy/vs15.py)、[v.py](strategy/v.py) | 原档不变，各流收盘停损从 2 倍权利金放宽到 3 倍（`Tier.stop`；XS3 / XRS3 的原档是 VS15M5X / XR） | [#41 记录 43](https://github.com/silverwolfxai/i/issues/41#issuecomment-6102016583)、[记录 45](https://github.com/silverwolfxai/i/issues/41#issuecomment-6102505078) |
| VS15I / VS15M5XRS3I | [vs15.py](strategy/vs15.py) | 原档不变，只做 IWM：IWM 该到期星期几挂牌前不开 RUTW 补位（`Tier.fill = False`）。原档的 RUTW 补位全段只成交过 1 笔 | [#41 记录 78](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117732501) |
| VS15M5XRS3IM1W2 / VS15M1W2I / VS15M5XRS3IM1W4 | [vs15.py](strategy/vs15.py) | VS15M5XRS3I / VS15I 的 iwm_mon1 宽 8% 改 2%（W4 = 改 4%，邻域）；只做 IWM 后这条流 2024-04-22 起才开 | [#41 记录 78](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117732501)、[记录 79](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117787963) |
| VS15M5XRS3IM1W2FB / VS15M1W2IFB | [vs15.py](strategy/vs15.py) | 原档不变，IWM 周二到期挂牌前（2024-04 以前）iwm_fri2 改开 IWM 自己的周五 → 周一 iwm_fri1_d25_w2（同 Δ、宽度、比例与额度位置；`Tier.alt`） | [#41 记录 82](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138242901)、[记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| VS15MID / VS15M5MID / VS1M5MID | [vs15.py](strategy/vs15.py) | 原档不变，收盘停损改用中间价的平仓成本判断是否触发（成交仍按对手价；`Tier.stop_mid`） | [#41 记录 47](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103234538)、[记录 49](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103410677) |
| VSC15 / VC2 | [vsc15.py](strategy/vsc15.py)、[vc2.py](strategy/vc2.py) | VS15 / V2 不变，平静时（20 日波动低）把小跌情景的尾部上限放宽到 1.25 / 1.5 倍 | [笔记](../.agents/notes/implemented/feature/2026-10-09-vsc-vc-tiers-vol-scaled-tail-caps.md) |
| V15 / V1 / V2 | [v.py](strategy/v.py) | L 系比例不变，按前一日 IWM / SPY 20 日波动反向定仓（0.5–1.5 倍）；× 1 / 1.5 / 2 | [笔记](../.agents/notes/implemented/feature/2026-10-09-v-tiers-inverse-vol-sizing.md) |
| L15 / L1 / L2 | [l.py](strategy/l.py) | IWM 13:30 + SPY 15:50 实盘执行上重选的 5 条流；× 1 / 1.5 / 2 | [笔记](../.agents/notes/implemented/feature/2026-10-09-l-tiers-full-l-reselect.md) |
| I15 / I1 / I2 | [i.py](strategy/i.py) | IWM 13:30 成交上重选的 5 条流；× 1 / 1.5 / 2 | [笔记](../.agents/notes/implemented/feature/2026-10-09-r-tiers-replace-current-1330-entry.md) |
| R15 / R1 / R2 | [r.py](strategy/r.py) | 长 EOD 上向前滚动选的 4 条流（IWM 周五→周一、周一→周二、周五→周二，SPY 周四）；× 1 / 1.5 / 2 | [笔记](../.agents/notes/implemented/feature/2026-10-09-r-tiers-replace-current-1330-entry.md) |
| E1 | [e1.py](strategy/e1.py) | R、I、L 三种选法各折选择的平均（16 条流） | [笔记](../.agents/notes/implemented/feature/2026-10-09-l-tiers-full-l-reselect.md) |
| PlanC（计划 C） | [planc.py](strategy/planc.py) | 旧档：IWM 周五→周一 + 周一→周二，0.20Δ、宽 8%、每笔 70%，持有到期 | [笔记](../.agents/notes/implemented/feature/2026-09-26-weekend-put-spread-iwm.md) |
| B4G / B4XG | [b4g.py](strategy/b4g.py) | 旧档：重押 IWM 周五→周一窄价差，加持仓尾部预算（B4G 按星期的上限、B4XG 任何情景 ≤ 95%） | [笔记](../.agents/notes/implemented/feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md) |
| C80G | [c80g.py](strategy/c80g.py) | 旧档：重押 IWM 周五→周一窄价差，不设尾部预算 | [笔记](../.agents/notes/implemented/feature/2026-10-08-b4g-c80g-monday-tuesday-quarter.md) |
| SOXLCW1（C + W1） | [soxl.py](strategy/soxl.py) | SOXL 21 天价差核心仓 + 周五一周快轮 | [笔记](../.agents/notes/implemented/feature/2026-09-27-soxl-spread-entry-exit-friday-round.md) |
| SOXLF（`spread.FINAL`） | [soxl.py](strategy/soxl.py) | SOXL 21 天 0.30Δ / 0.10Δ 价差，VRP ≥ 0.15 才开 | [笔记](../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md) |
| 老K CSP（不上榜） | — | SOXL 周期权 CSP 逐笔验证，不是账户回测；QQQ / SOXX 远价外窄价差不可行 | [笔记](../.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md) |

## 现行做法

现行各档回测时的做法，是策略设定，不是规矩，新策略可以改。细则写在各策略文件和 `scripts/plugin/weekday.py` 的 docstring 里。

| 项 | 现行做法 |
|---|---|
| 期权数据 | ThetaData 真实盘口。期权 EOD 2020-01 起（Value，`data/extra/theta/raw`）；IWM 1 分钟 NBBO 2021-06 起，SPY 2020-01 起。框架只把策略要的时刻（13:30、15:50）的整条链缓存到 `scripts/_cache/minute/`。覆盖以 `data/` 为准 |
| 标的与指数日线 | yfinance 日线（`data/yf/<T>.parquet`）。没有这个文件时读不复权日线 `raw_<T>`，按 `scripts/engine/market.py` 的 `SPLITS` 还原拆股前的真实成交价（SOXL 2021-03-02 1 拆 15；2023-06 起与 ThetaData 股票 EOD 逐日一致） |
| 开仓时点 | 按星期几价差：IWM 流 13:30、SPY 流 15:50，用该分钟截至当时的最后有效报价选腿；那天没有分钟报价就改到收盘用 EOD 盘口。SOXL：每天收盘用 EOD 盘口 |
| 额度顺序 | 同一天按开仓时刻先后抢在场额度与尾部预算：IWM（含 RUTW 补位）在前、SPY 在后，同一时刻按档位列出的顺序 |
| 挂牌缺口 | IWM 周一 / 周三到期 2021-10、周二到期 2024-04 才挂牌。此前周五→周一、周一→周二、周一→周三、周五→周二四个开仓位改开同参数的 RUTW，收盘按 EOD 成交、整数张、现金交割；RUTW 也没有就不开。名字带 I 的档（`Tier.fill = False`）只做 IWM，挂牌前这些开仓位不开 |
| 门槛 | VIX ≤ 30；周五开的流另要 VIX / VIX3M < 1（计划 C 不查）；持有 ≥ 2 天的流持有期内没有 FOMC 决议日；到期跨长假不开。盘中开仓用前一交易日收盘值，收盘开仓用当天收盘值 |
| 定仓 | 张数 = floor(比例 × 波动倍数 × 上一交易日收盘权益 / 每组最大亏损)；在场最大亏损合计 ≤ 权益；尾部预算按档位的情景与上限削张数，基准价盘中用该分钟最近到期的平价远期、收盘用收盘价 |
| 出场 | 持有 ≥ 2 天的流：收盘按对手价平仓成本 ≥ 3 × 权利金（亏 2 倍）就平，SPY 多天流另有止盈 30%；1 天流持有到期。SOXL：止盈 70%（W1 50%），不设停损 |
| 到期 | 框架按标的到期日收盘价的内在价值现金交割。策略在到期日 15:50 看平价远期（没有分钟报价改看收盘价），在两行权价之间或离短腿 < 0.25% 时只买回短腿；RUTW 现金交割，不买回 |
| 成交 | 市价单按下单时刻对手价（卖按 bid、买按 ask），佣金 $0.65 / 张 / 腿。VS15M5 的盘中开仓是限价单，此后逐分钟真实报价的对手价净价触及限价才按限价成交 |
| 与设计笔记的差别 | 盘中开仓的门槛只看前一交易日收盘（笔记是"此刻或前一日任一通过"，框架没有盘中 VIX）；尾部预算的 SPY 基准价取最近到期的远期；旧档按上面的时点执行（原设计收盘开仓）。逐条核对见 [#62 记录 12](https://github.com/silverwolfxai/i/issues/62#issuecomment-6099087208) |
| 不模拟 | 提前行权；盘后大跌把价外短腿推进价内后的行权（2023 年起的样本里只有 2025-04-02 一次，约 −5% 到 −8% 权益）；闲置现金利息 |

## 旧链总览（历史对照）

迁到新框架前的榜单：旧链（`sellput/explore/`）按 slip 0.5 成交，数字从 `sellput/explore/intraday/out/s26_spec.csv` 与 `out/e6_cap1m.csv` 逐格搬来（[#58](https://github.com/silverwolfxai/i/issues/58)），只作对照。
旧链各档的流与比例在 `sellput/explore/opt/strategy.py`，详细说明见 [2848d97 的 sellput/README.md](https://github.com/silverwolfxai/i/blob/2848d97/IB2/sellput/README.md)。SOXL 两行不分 IS / OOS。

| # | 策略 | 状态 | 全段年化 / 回撤 | 全段 Calmar | IS 年化 / 回撤 | OOS 年化 / 回撤 | $1M 全段年化 / 回撤（Calmar） | 同跌 3% / 12% |
|---|---|---|---|---|---|---|---|---|
| 1 | VSC15 | 观察 | 65.6% / −13.4% | 4.88 | 55.0% / −13.1% | 127.5% / −13.2% | 68.5% / −18.6%（3.68） | −31% / −50% |
| 2 | **VS15** | 默认 | 62.5% / −13.1% | 4.76 | 52.7% / −13.1% | 113.5% / −13.9% | 65.6% / −18.7%（3.52） | −29% / −50% |
| 3 | VC2 | 观察 | 87.6% / −19.4% | 4.53 | 69.0% / −19.4% | 224.5% / −18.9% | 92.6% / −24.1%（3.84） | −49% / −65% |
| 4 | **VS1** | 可选 | 39.7% / −9.1% | 4.34 | 32.8% / −8.9% | 91.6% / −9.2% | 43.1% / −12.7%（3.40） | −20% / −35% |
| 5 | **V15** | 可选 | 55.9% / −13.8% | 4.05 | 45.8% / −13.8% | 125.4% / −12.9% | 59.6% / −18.6%（3.20） | −28% / −50% |
| 6 | V1 | 对照 | 36.0% / −9.2% | 3.93 | 28.9% / −9.2% | 86.3% / −9.3% | 39.2% / −12.8%（3.06） | −19% / −35% |
| 7 | **V2** | 可选 | 76.4% / −19.8% | 3.87 | 61.2% / −19.8% | 191.2% / −13.8% | 82.2% / −24.2%（3.39） | −33% / −65% |
| 8 | L15 | 对照 | 55.1% / −16.1% | 3.43 | 44.6% / −16.1% | 118.4% / −14.2% | 59.1% / −22.6%（2.62） | −28% / −50% |
| 9 | **L2** | 可选 | 79.2% / −23.3% | 3.40 | 64.2% / −23.3% | 166.6% / −18.6% | 81.3% / −29.2%（2.79） | −37% / −65% |
| 10 | R2 | 对照 | 64.0% / −20.9% | 3.06 | 53.6% / −20.9% | 133.8% / −12.9% | 63.9% / −23.1%（2.77） | −32% / −65% |
| 11 | E1 | 对照 | 30.1% / −10.2% | 2.93 | 24.9% / −10.2% | 53.3% / −5.8% | 32.2% / −15.2%（2.12） | −17% / −35% |
| 12 | I2 | 对照 | 72.4% / −25.9% | 2.79 | 57.0% / −25.9% | 178.8% / −13.0% | 73.8% / −27.3%（2.70） | −38% / −65% |
| 13 | R15 | 对照 | 47.5% / −17.8% | 2.67 | 39.8% / −17.8% | 98.8% / −8.6% | 48.2% / −21.0%（2.29） | −25% / −50% |
| 14 | **L1** | 可选 | 36.3% / −13.9% | 2.60 | 29.7% / −13.9% | 79.9% / −11.1% | 39.0% / −15.5%（2.52） | −20% / −35% |
| 15 | R1 | 对照 | 31.1% / −12.6% | 2.47 | 25.8% / −12.6% | 58.1% / −6.7% | 32.3% / −15.2%（2.12） | −17% / −35% |
| 16 | I15 | 对照 | 52.0% / −22.3% | 2.34 | 41.1% / −22.3% | 122.4% / −8.7% | 53.8% / −24.6%（2.19） | −29% / −50% |
| 17 | I1 | 对照 | 33.5% / −15.1% | 2.22 | 27.0% / −15.1% | 68.7% / −9.5% | 35.7% / −17.7%（2.01） | −20% / −35% |
| 18 | 计划 C | 历史 | 52.3% / −26.9% | 1.94 | 40.3% / −26.9% | 120.6% / −6.8% | 53.6% / −27.7%（1.94） | −20% / −72% |
| 19 | B4XG | 历史 | 120.0% / −69.9% | 1.72 | 87.3% / −69.9% | 397.0% / −10.1% | 117.3% / −67.3%（1.74） | −53% / −95% |
| 20 | B4G | 历史 | 103.6% / −61.0% | 1.70 | 76.7% / −61.0% | 299.9% / −8.7% | 101.3% / −61.7%（1.64） | −43% / −86% |
| 21 | C80G | 历史 | 58.4% / −44.7% | 1.31 | 45.9% / −44.7% | 133.2% / −7.3% | 60.0% / −46.4%（1.29） | −31% / −58% |
| 22 | SOXL C + W1 | 历史 | 57.0% / −43.5% | 1.31 |  |  |  | 在场风险峰值 83%，跌破长腿亏满 |
| 23 | SOXL `spread.FINAL` | 历史 | 22.3% / −26.9% | 0.83 |  |  |  | 在场风险峰值 47%，跌破长腿亏满 |

## 已否方向

都是旧链（口径 U / L、slip 0.5）下的判定，重开前先在 `IB2/scripts` 框架下重跑。详情见笔记。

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
| 1-min 盘口回测（IWM 流） | 已做 | [盘中分钟报价检验](../.agents/notes/implemented/testing/2026-10-09-intraday-minute-quote-timing.md)、[盘中盘口提案](../.agents/notes/proposed/testing/2026-09-26-sell-put-intraday-quote-backtest.md) |
| 长 EOD 上改进 R 系（2026-10-09，向前滚动判）：停损 1 / 1.5 / 3 倍、每个开仓位 2 个结构、扩网格单独用、回撤 > 10% 半仓、按 VIX 定仓、200 日均线、新旧档各半、资金效率打分不分级 | 维持 | [在长 EOD 上继续改进](../.agents/notes/implemented/testing/2026-10-09-long-eod-refine.md) |
| 完整 L 执行上的选法与集成（2026-10-09，`intraday/s16_lsel.py`）：只平均 L 选法各折选择（E_L）、三种选法平均后再 × 1.5 / 2 | L 下做的 | [L 系重选与 E1](../.agents/notes/implemented/feature/2026-10-09-l-tiers-full-l-reselect.md) |
| L 系按波动定仓（2026-10-09，`intraday/s18_invvol.py`）：当天新单 × clip(τ / X, 0.5, 1.5 或 2.0)，X = 前一交易日 VIX 或 IWM、SPY 20 日已实现波动，τ = 训练段中位数 | 已实现波动、上限 1.5 收为 V 系 | [V 系：按波动反向定仓](../.agents/notes/implemented/feature/2026-10-09-v-tiers-inverse-vol-sizing.md) |
| V 系定仓的三种细化（2026-10-09，`intraday/s19_vsel.py`–`s21_tsover.py`）：选档里带定仓重选、换波动估计（10 / 60 日、max(5, 20 日)、EWMA，训练段挑）、VIX / VIX3M 倒挂再减仓 | 维持 V 系 | [V 系定仓细化（否决）](../.agents/notes/rejected/feature/2026-10-09-v-tiers-sizing-refinements.md) |
| 选档加 SPY 周五→周二开仓位（2026-10-09，`intraday/s22_sf2.py`）：`u_long_select` 的 `sf2` 变体重选，比 V 系 | 收为 VS1 / VS15 | [VS 系：加 SPY 周五→周二开仓位](../.agents/notes/implemented/feature/2026-10-09-vs-tiers-spy-fri-tue-slot.md) |
| 持有到期的流同到期加卖 call 价差（铁鹰，2026-10-09，`intraday/s23_condor.py`）：Δc 0.10–0.25、宽 1%，风险按铁鹰真实最大亏损，训练段挑 Δc | 不收 | [铁鹰 call 翼（否决）](../.agents/notes/rejected/feature/2026-10-09-iron-condor-call-wing.md) |
| 选档爬山目标改成去掉最好一年（2026-10-09，`intraday/s24_trim.py`，`U_VARIANT=...+sf2+trim`） | 不收 | [选档去掉最好一年（否决）](../.agents/notes/rejected/feature/2026-10-09-selection-trim-best-year.md) |
| 平静时按波动放宽小跌情境的尾部上限（2026-10-09，`intraday/s25_capvol.py`，`unified.run(cap_scale=...)`） | 按事先定的标准不收，用户决定仍收为 VSC15 / VC2 | [尾部上限随波动放宽（标准判否）](../.agents/notes/rejected/feature/2026-10-09-vol-scaled-tail-caps.md)、[VSC15 / VC2](../.agents/notes/implemented/feature/2026-10-09-vsc-vc-tiers-vol-scaled-tail-caps.md) |
| VSC15 量化评审（2026-10-09，[#41](https://github.com/silverwolfxai/i/issues/41)，`intraday/s27_vsc15_audit.py`）：双重杠杆、尾部上限实际卡点、增量来源、权利金厚度、slip 敏感性、实盘额度顺序 | 口径修正，不是新变体 | [额度顺序对齐实盘](../.agents/notes/implemented/bug-fix/2026-10-09-l-basis-quota-order-follows-entry-time.md) |
| 反向罗素配对：卖 RUTW 有限风险 put spread、买配比 IWM put | 维持 | [同因子保护、反向配对与盘中数据依赖](../.agents/notes/implemented/testing/2026-09-29-same-index-hedge-and-intraday-data-gate.md) |
| IWM 卖方搭配同到期 RUTW put（同罗素因子保护，h = 0.5 / 1） | 维持 | [同因子保护与盘中数据依赖](../.agents/notes/implemented/testing/2026-09-29-same-index-hedge-and-intraday-data-gate.md) |
| 盘中开仓改限价单的其余变体（2026-10-10，`scripts` 框架，[#41 记录 37](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100488895)）：中间价不追 VS15M0（年化 43.1% 低于 VS15，不算进步）；中间价追 VS15M0C（3.52）、让一半追 VS15M5C（3.45）算进步但 Calmar 低于 VS15M5，不进榜 | M5 进榜 | [#41 记录 37](https://github.com/silverwolfxai/i/issues/41#issuecomment-6100488895) |
| 新框架下删 SPY 周四流（2026-10-10，`scripts` 框架，旧链 B2 时已否，按对手价成交是新机制所以重开）：市价版 VS15X（2.79）/ VS15XR（2.86）对 VS15（3.35）回撤加深到 −17.0%，不算进步 | 限价版 VS15M5X / XR 算进步进榜 | [#41 记录 41](https://github.com/silverwolfxai/i/issues/41#issuecomment-6101249215) |
| 新框架下不设收盘停损（2026-10-10，`scripts` 框架）：VS15NS（1.93）/ VS15M5NS（2.43）年化更高但回撤翻倍到 −26.5% / −23.2%，不算进步 | 放宽到 3 倍（S3）进榜 | [#41 记录 43](https://github.com/silverwolfxai/i/issues/41#issuecomment-6102016583) |
| 停损按最大亏损的 50% / 75%（VS15M5W50 / W75，2026-10-10）：收盘时从未触发，逐笔等于不设停损，回撤 −23.2%，不算进步 | 中间价触发（MID）进榜 | [#41 记录 47](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103234538) |
| 中间价触发 × 停损 3 倍（VS15M5MIDS3，2026-10-10）：对 VS15M5MID（4.26 vs 4.69）与 VS15M5S3（4.42）都不算进步，两者重叠 | 维持 MID / S3 分开 | [#41 记录 49](https://github.com/silverwolfxai/i/issues/41#issuecomment-6103410677) |
| iwm_fri2 加宽到 3% / 4%（对手价成交下重开，2026-10-11）：VS15F3（2.98）/ F4（2.73）对 VS15、VS15M5F3（3.53）/ F4（3.20）对 VS15M5，年化少 5–12pp、回撤不变，都不算进步 | 维持宽 2% | [#41 记录 51](https://github.com/silverwolfxai/i/issues/41#issuecomment-6104196106) |
| IWM 限价单挂到 15:00（VS15M5T15 / VS1M5T15，2026-10-11）：IS 不变，OOS 因 2026-08-28 那笔成交而变差，Calmar 3.71 / 3.07，不算进步 | 维持挂到 13:59 | [#41 记录 53](https://github.com/silverwolfxai/i/issues/41#issuecomment-6104936491) |
| IWM / SPY 流换成现金交割的迷你指数期权 MRUT / XSP（2026-10-11，`Tier.index`）：VS15IXR（只换 IWM → MRUT）20.7% / −51.8% / 0.40 对 VS15，压力日盘口付到两倍宽度（2024-08-05 一笔 −$25k）、平常日子边际也较薄、21% 的单张数超过盘口量，不算进步；现金交割省掉到期买回的上限六年只约 $4k（IWM 持有到收盘反而更差），XSP 三个变体（VS15IXS / VS15IX / VS15MIDIX）因此未跑 | 维持 ETF 期权 | [#41 记录 56](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108186307) |
| 权利金厚度的动态开仓门槛（2026-10-11，`Tier.thin`）：cw 低于该流之前候选的 1/3 分位就不开（VS15PT、VS15MIDPT），1/4 分位作邻域（VS15PT25）。全段年化 47.5% / 50.0% / 45.0%，但回撤加深到 −15.7% / −15.7% / −15.3%，Calmar 3.03 / 3.19 / 2.94，都不算进步；OOS 98.7% / −6.6%，IS 年化反而降到 35.6%（VS15 39.8%），领先全部来自 OOS。另：到期前夜按 σ 距离整组平仓的逐笔反事实（只做诊断）全段少赚约 $77k | 维持不设 | [#41 记录 58](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108444836)、[记录 59](https://github.com/silverwolfxai/i/issues/41#issuecomment-6108718306) |
| 跨日尾部预算预留（2026-10-11，`Tier.reserve`）：周四的单算尾部预算时先扣掉一笔按周五 iwm_fri2 最近一次几何放大的虚拟仓位（VS15RF / VS15MIDRF 全额，VS15RF50 一半作邻域）。VS15RF 49.5% / −17.0% / 2.92、VS15MIDRF 53.1% / −17.0% / 3.12、VS15RF50 43.7% / −17.0% / 2.57，都不算进步。IS 段 RF 更好（40.1% / −12.0% vs 39.8% / −13.4%），但 spy_thu6 几乎被挤掉（154 → 27 笔）、iwm_fri2 张数放大约 1.8 倍，OOS 2026-08 那串周二走坏的 iwm_fri2 把回撤加深到 −17%；一半预留在 IS 反而更差（36.3% / −16.3%），比例脆弱。另：spy_thu6 全段净亏 −$6.7k 是 IS +$11.5k、OOS −$18.1k，IS 里它是赚钱的分散 | 维持按开仓时刻先后 | [#41 记录 60](https://github.com/silverwolfxai/i/issues/41#issuecomment-6110616361)、记录 61 |
| 到期日（周二）盘中条件停损（2026-10-11，`Tier.xstop` + 框架 `stop` 单）：到期日 09:45–15:49 每分钟看收盘停损那条线，触发那一分钟按对手价整组平（VS15XE 对手价触发、VS15MIDXE 中间价触发、VS15XE3 倍数 3 作邻域）。全段 34.1% / −27.0% / 1.27、32.7% / −27.1% / 1.20、36.5% / −20.1% / 1.81，年化更低、回撤更深，都不算进步。触发的 16 笔里 13 笔抱着更好（IS 9 笔里 8 笔），到期日盘中路径多半回头，停损卖在当天低点；回撤加深在 2025-01 → 05 | 维持 15:50 只买回短腿 | [#41 记录 63](https://github.com/silverwolfxai/i/issues/41#issuecomment-6112593238)、[记录 64](https://github.com/silverwolfxai/i/issues/41#issuecomment-6113043768) |
| iwm_fri2 按到期日拆到周二 + 周三（2026-10-11，新流 `iwm_fri3_d25_w2`，同一刻开仓、同 Δ / 宽度）：VS15W50 / VS15MIDW50 对半、VS15W33 三分之一作邻域、VS15W100 全挪周三作拆解。全段 40.3% / −26.5% / 1.52、40.6% / −26.2% / 1.55、42.7% / −20.2% / 2.11、39.1% / −37.6% / 1.04，都不算进步。两半同跌情景下的到期亏损形状相同，周五尾部上限先被周二那半吃掉（张数仍是原档的 77%），2024-04 后周三那半约 100 周只开出 31 周，分散没有发生；回撤来自 2024-04 以前周二到期还没挂牌时多出来的周三单（99 笔净 +$2.6k、亏损合计 −$52.8k）。两半都开的周相关 IS 0.26 / OOS 0.72 | 维持只开周二 | [#41 记录 66](https://github.com/silverwolfxai/i/issues/41#issuecomment-6114552886)、[记录 67](https://github.com/silverwolfxai/i/issues/41#issuecomment-6114803069) |
| 限价开仓的成交确认（2026-10-12，框架 `Order.confirm`）：穿价 1 tick（VS15M5P1）、连续 2 分钟（VS15M5H2）。全段 39.6% / −11.8% / 3.34、39.3% / −12.1% / 3.26，对 VS15M5 都不算进步：成交 503 → 410 / 415 笔，漏掉的多是赚钱的主力单。起因（"利润来自开仓边际"）是第 30 轮拆解的符号错误，本行只作成交模型的敏感性检验 | 维持第一次触价即成交；M5 是否可用要靠实盘小额成交率 | [#41 记录 72](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117149828)、[笔记](../.agents/notes/implemented/testing/2026-10-12-limit-entry-confirmation.md) |
| 周一的 IWM 流改在上午开（2026-10-12，`Tier.at`）：iwm_mon1_d25_w8 / iwm_mon2_d10_w8 改 09:45（VS15AM、VS15MIDAM）、10:30 作邻域（VS15AM1030），iwm_fri2 换成周一 09:45 → 周二作拆解（VS15F2AM）。全段 45.2% / −16.5% / 2.74、48.0% / −15.6% / 3.08、44.4% / −16.1% / 2.75、25.2% / −15.7% / 1.60，都不算进步。IS 里周一上午的"衰减"有四分之三是方向（IS 周一上午 IWM 68% 在涨），上午新卖的单吃不到，还多扛当天的跌势（2025-03-03、03-10、07-07）；F2AM 说明扛周末的那段仓位不能省 | 维持 13:30 | [#41 记录 73](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117193412)、[记录 74](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117421600) |
| 挂牌前用 IWM 周五到期 + 周二收盘提前买回替代周二到期（2026-10-12，第 36 轮只研究，`sellput/explore/r36/early_exit.py`）：每周按 Δ0.25 / 宽 2% 开 1 组，2024-04 以前损益 ÷ 宽度 −0.4%（按中间价平 +0.3%）、残差 −1.5%；2024-04 以后也只有 1.1%，现行周二到期 7.7% / 6.5%（IS / OOS）。周末溢价只在周末后马上到期的期权上，7 天期到周二还剩大半时间价值，提前平又多过一次价差；持有到下周五（残差 +0.2% / +0.9%）也一样，收益几乎全是方向。没有机制，不登记回测变体 | 维持挂牌前不开 | [#41 记录 81](https://github.com/silverwolfxai/i/issues/41#issuecomment-6118020083) |
| 纯 IWM：VS15M5XRS3IM1W2 再去掉两条 SPY 流（2026-10-12，VS15M5XRS3IM1W2O，第 35 轮只报）：全段 54.3% / −8.3% / 6.51，不算进步，差距全在 2024-04 以前（IWM 周二到期没挂牌，纯 IWM 一年 1.7%）；OOS 130.2% / −8.2% 更好，2024-04-22 起切段 175.3% / −8.3% 对 174.2% / −8.4%，挂牌后两条 SPY 流基本中性 | 要不要去 SPY 由用户定 | [#41 记录 80](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117832955) |
| iwm_mon1 改窄但保留 RUTW 补位（2026-10-12，VS15M5XRS3M1W2，第 34 轮拆解）：64.9% / −10.2% / 6.34 对 VS15M5XRS3，不算进步；多出的 2 笔 RUTW 周一单（2021-11-29、2024-04-01，各 1 张）合计 −$3.0k，回撤因此加深。只做 IWM 的同一改动（VS15M5XRS3IM1W2）算进步 | 只做 IWM，不用 RUTW 补位 | [#41 记录 78](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117732501)、[记录 79](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117787963) |
| 周一两条 IWM 流改窄（2026-10-12，新流 `iwm_mon1_d25_w4`、`iwm_mon2_d10_w2` / `w4`）：宽 8% → 2%（VS15MW2、VS15MIDMW2）、→ 4% 作邻域（VS15MW4）、只改 iwm_mon1 作拆解（VS15M1W2）。全段 45.0% / −18.4% / 2.45、47.3% / −18.4% / 2.57、45.0% / −15.9% / 2.84、46.2% / −17.0% / 2.72，都不算进步。依据是逐周单位价差的测量（每单位尾部预算收的溢价宽 2% 是宽 8% 的 2.6–2.8 倍，记录 75）：iwm_mon1 改窄在 IWM 周二到期挂牌后确实多赚（IS $4.3k → $8.5k、OOS $10.1k → $15.7k），但回撤出在 2021-10 → 2022-12 与 2024-04-02 的 RUTW 补位单（窄价差一跌亏满宽度），iwm_mon2 改窄更差；测量区间没覆盖补位那段 | 维持宽 8% | [#41 记录 76](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117478562)、[记录 77](https://github.com/silverwolfxai/i/issues/41#issuecomment-6117509035) |
| IWM 周二到期挂牌前，iwm_fri2 改开 IWM 自己的周五 → 周一（2026-10-13，`Tier.alt`，VS15M5XRS3IM1W2FB 主变体、VS15M1W2IFB 套档）：全段 82.4% / −32.0% / 2.57、58.5% / −40.0% / 1.46，不算进步。挂牌前周五的尾部预算在 2022-11 以前整段空着（RUTW 补位整数张开不出来），替身流挂牌前 95 笔 +$39.5k，但 2022-06-10 那个周末（门槛挡不住）亏掉权益的 24.6%，成为最大回撤段 | 维持挂牌前不开 | [#41 记录 82](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138242901)、[记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| iwm_fri2 / iwm_mon1 / spy_fri2 的 Δ 与宽度，按"实际卡住的尾部预算"测（2026-10-13，`sellput/explore/r37/budget_unit.py`，只研究）：iwm_fri2 的 Δ0.20 / 0.25 / 0.30 × 宽 1% / 1.5% / 2% 九格，每单位预算的收益最大差 0.3%/笔、配对 t 都在 ±1.5 以内；宽 1% 在 IWM 跌 2–3% 时就亏满，占的是更低一档的上限，记录 75 的"窄的单位溢价高"被分级上限抵消 | 结构饱和，维持 Δ0.25 / 宽 2% | [#41 记录 82](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138242901) |
| 去掉前一交易日的 VIX / 期限结构门槛（2026-10-13，只查不登记）：2024-04 起被门槛挡掉的 iwm_fri2 10 周、iwm_mon1 8 周全部赚钱（每单位预算 4.1% / 3.8%，多是急跌后的反弹），但 2022 年同一门槛挡掉的 iwm_fri1 9 周平均 −2.45%、最差 −26.5%；门槛的价值随行情变，现行档样本里没有熊市 | 维持门槛 | [#41 记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| 周二到周四的空闲预算（2026-10-13，`sellput/explore/r37/midweek.py`，只研究）：IWM 五个平日开仓位按 Δ0.25 / 宽 2% 逐周测，每单位实际预算只有周二 → 周三的残差 IS / OOS / 2022 都为正（每笔 0.47% / 0.79% / 0.44%，t < 2，年化夏普 0.7–1.6，最差 −25%），其余在 0 附近或为负；iwm_fri2 是 2.28% / 1.89% | 维持平日不开 | [#41 记录 83](https://github.com/silverwolfxai/i/issues/41#issuecomment-6138310403) |
| 新支付结构与信用信息：卖一买二 put 反向价差、原价差加上行 call、HYG/TLT 与 XLF/SPY 残差信号（只用 2023-06 前数据训练） | 维持 | [第二轮研究与费用对齐](../.agents/notes/implemented/testing/2026-09-29-payoff-shapes-credit-information-round2.md) |
