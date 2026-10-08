# ab_xasset：A/B 档参数的跨标的验证

A/B 的流参数与门槛原样搬到别的高流动性期权（SPY、QQQ、SPXW、RUTW、GLD、TLT、SLV、AAPL、AMZN、META、MSFT、GOOGL、NVDA、TSLA）的真实 EOD 盘口上，不重新选参。
结论、表格与取舍见 [跨标的验证笔记](../../../../.agents/notes/implemented/testing/2026-10-05-ab-cross-asset-robustness-tuesday-gap.md)、[C80 笔记](../../../../.agents/notes/implemented/feature/2026-10-05-c80-weekend-heavy-robust-tier.md) 、[真实表现体检](../../../../.agents/notes/implemented/testing/2026-10-05-real-performance-audit-tails-expiry-cost.md) 和 [IBKR 到期处理与甜点平仓日](../../../../.agents/notes/implemented/feature/2026-10-05-ibkr-expiry-handling-short-buyback.md)；README 二.5 有摘要。

运行（本目录，`PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B <脚本>`，只读本地缓存）：

| 顺序 | 脚本 | 产出 |
|---|---|---|
| 1 | `panel.py SYM ...` | `out/panel_<SYM>.pkl`：每个开仓日 × (h, Δ, 宽度) 的逐笔路径（选腿同 `opt/g01_paths.one`，只留 NYSE 交易日） |
| 2 | `cells.py` | `out/trades.parquet`：slip 0.5 的 ror、止盈 30% / 50% 重放、三道门槛与财报标记 |
| 3 | `analyze.py` | `out/report.md` 与 `out/t*.csv`：T1 日历机制、T2 流原样迁移、T3 Δ 剖面、T4 门槛、T5 出场、T6 隐含 / 实际方差、T7 按组聚合 |
| 4 | `transfer.py` | `out/transfer.csv`：A / B2 的 IWM 流换成别的标的，Δ × 宽度整体扫描（README 口径） |
| 5 | `gapfill.py` | `out/gapfill.csv`：IWM 周二到期挂牌前用 RUTW 补位的补缺口口径（6 个档位 × 8 个条件） |
| 6 | `feedback.py` | `out/feedback.csv`、`out/feedback_tail.csv`：FOMC 只管 h ≤ 2、C × k、C80、B4X 两个口径；账本尾部 |
| 7 | `neighbourhood.py`、`tilt.py` | `out/neighbourhood.csv`、`out/tilt.csv`：C80 对 A5 的 80 次邻域、按周重抽与去漂移重抽 |
| 8 | `realperf.py`（`--tails` 只跑第 5 项） | `out/realperf_*.csv`：逐流衰减、补缺口口径按周重抽（全段 / 52 周）、实际路径、Deflated Sharpe、样本见过的罗素 ≥ 3% 跳空次数 |
| 9 | `expiry.py` | `out/expiry_*.csv`：旧到期平仓规则（短腿价内或离现价 0.5% 内整单平）的审计，已由 10 的 IBKR 规则取代 |
| 10 | `expiry_rule.py` | `out/expiry_rule_*.csv`：按 IBKR 规则的到期日处理（Z0–Z3 区间、只买回短腿的 MIN_b / MINL_b / ANCHOR_b、钉住带 b 的甜点）；盘后穿价（yf 1h 日内线）、15:50 决策窗口（5m 线）、交割后保证金、DELIVER（交割后次日开盘清掉）、下午曝险检查与账户影响 |
| 11 | `closeday.py`（`--rebuild` 重建缓存） | `out/closeday.csv`、`out/closeday_best.csv`、`out/closeday_panel_{IWM,SPY}.pkl`：9 条 A/B 流的"甜点平仓日"，到期 H' = 1..10 × 平仓日 c = 1..H'（含 TP30 版本），与现状流配对比较；HOLD 格报结算价夹在两行权价之间的占比 |
| 12 | `dynexit.py`（`--rebuild` 重建面板，`--build-only` 只建面板） | `out/dynexit_dataset.parquet`、`out/dynexit_policies.csv`、`out/dynexit_cells.csv`、`out/dynexit_panel_{IWM,SPY}.pkl`：4 条多日流（iwm_mon2、iwm_fri2、spy_fri5、spy_thu6）的动态平仓：日历 / 事件 / 线性 / 深度 2 树 / VRP 五族规则，IS 选参，REP 与 QQQ / SPXW / RUTW 跨标的验证；无候选。`_xc` 后缀 = 持有到期扣 IBKR 到期规则成本；`dynexit_accounts*.csv` = P1 接入 A5 / C80 / C / B4 / B4X 的账户层对比 |
| 13 | `expiry_dyn.py` | `out/expiry_dyn_{frontier,picks,cond_medians}.csv`：到期日买回带宽度做成动态（VIX / 已实现波动 / 日内波动缩放、报价隐含、盘后财报日加倍）与固定 0.25% 的成本–风险前沿；风险 = 残留盘后穿价 + 预期漏单，成本 = 账户 ΔCAGR；IS 选、REP 单列 |

数据：`download/thetadl.py option-eod`（QQQ 2026-05 → 09、7 只个股 2026-01 → 09，`--max-dte 14`），其余标的用已有缓存；个股结算价经 `download/yfdata.py` 补日线。
`common.py` 把 `data.yf_daily` 换成只读已有文件（缺文件才下载），保证与 `opt/` 既有结果同一份输入。下载日志在 `logs/`。
