# B2 短腿分层：0.15/0.30 Δ 两档替代 0.20 Δ 宽 4% IWM 流

只研究 B2 里的两条宽 4% 流 `iwm_fri1_w4`、`iwm_mon1_w4`：每个原组合（1 单位 0.20Δ 价差）换成
同一开仓日、同一到期、同一 4% 宽的 0.15Δ 与 0.30Δ 两个真实价差的非负连续组合 (w15, w30)，
同时匹配**初始 risk** 与**实际净 Delta**：

    w15·risk15 + w30·risk30 = risk20        risk = (Ks−Kl)·100 + 开仓现金流
    w15·d15   + w30·d30    = d20            d = Σ qty·Δ，Δ 由真实 EOD 盘口经 put-call parity + Black-76 反解

其余 6 条 B2 流逐字保留；`ladder_guard` 在匹配解之上再加"入场时静态到期情景
F·(1−2%/3%/5%/8%/12%) 的损失均不劣于原结构"（差 < −1e−9 即拒绝，回退原交易）。

## 重跑

    cd E:/GithubProject/i
    PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_ladder_research/run.py
    PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_ladder_research/test_run.py [--full]

输出：`results.json`（18 行 case × capital × slip + `coverage`/`integer_deviation`）、
`daily_equity.csv`、`coverage.csv`、`solutions.csv`、`stress.csv`、`integer_deviation.csv`、`gap_evidence.csv`。
全程离线、只读既有缓存（`g01_IWM.pkl`、`_enriched/IWM_dte50.parquet`、`out/trades/*.pkl`、`data/yf/*.parquet`），
缺失即明确失败；禁用目标 Δ 与合成 Greeks。

## 口径

现行 `strategy.TIERS['B2']`；FOMC 决议日在进程内补 2023-06-14；固定 B2 日历 2023-06-01 → 2026-09-23（688 个交易日）；
主模式 legacy：`bt.portfolio(risk_frac=0.1, max_util=1.0, cash_rate=None, integer_notional=capital)`，整数张、无利息、
原费用（每腿 $0.65；分层组合按权重分摊，等价于 (n15+n30) 个价差的费用）；slip 0.5 / 1.0；$25k/$100k/$1M。
区间：IS ≤ 2025-09-24、REP ≥ 2025-09-25（REP 早已反复查看，不称新样本外）。
压力是"入场日隐含远期 F 下的静态到期公式情景"，不是历史期权 MTM。

## 主结果：真实整数执行（2026-09-29 修复后）

`results.json → results`（36 行 = 3 case × 3 资金 × 2 slip × legacy/current_equity）按实际整数张成交：
原结构定出 u 组 → 换成整数 (n15, n30)（先四舍五入，实际 risk > u·risk20 时逐张削去向上取整最多的一档；
两档都为 0 → 原交易）；P&L = n15·pnl15 + n30·pnl30（含每张 $1.3 费用），占用风险、费用都按实际张数。
`ladder_guard` 只在整数张 + 实际费用下复检五档到期情景（任一档更差 → 原交易）。逐笔见 `execution.csv`，
逐日见 `daily_equity.csv`；父代理 `../b2_acceptance/verify_ladder_integer.py` 从 execution.csv 独立重建 36 条净值（max diff 1.4e−14）。

| case（legacy） | 25k .5 | 100k .5 | 1M .5 | 25k 1.0 | 100k 1.0 | 1M 1.0 |
|---|---|---|---|---|---|---|
| baseline | 233.98% / −16.98% | 248.14% / −17.02% | 252.73% / −17.10% | 218.71% / −16.74% | 231.05% / −17.24% | 234.90% / −17.40% |
| ladder_match | 229.05% / −17.09% | 242.28% / −17.85% | 246.26% / −17.95% | 214.40% / −17.17% | 224.58% / −18.16% | 228.75% / −18.25% |
| ladder_guard | 227.99% / −17.09% | 241.49% / −17.84% | 244.91% / −17.95% | 213.81% / −17.17% | 222.44% / −18.15% | 227.96% / −18.24% |

current_equity 敏感性（各自对照同口径 baseline）同样全部更差。结论：12 个条件下分层都不改善收益与回撤。

## 诊断：连续权重（分数张，不可执行）

以下为修复前的连续权重结果，现只保存在 `results.json → continuous_diagnostic` 与
`daily_equity_continuous_diagnostic.csv`，不作为可执行结果。

## 结果（连续诊断，18 行，CAGR / 最大回撤 / sharpe_full / REP）

| case | 25k .5 | 100k .5 | 1M .5 | 25k 1.0 | 100k 1.0 | 1M 1.0 |
|---|---|---|---|---|---|---|
| baseline | 233.98% / −16.98% / 3.955 / 305.4% | 248.14% / −17.02% / 3.996 / 308.2% | 252.73% / −17.10% / 4.008 / 308.9% | 218.71% / −16.74% / 3.834 / 281.6% | 231.05% / −17.24% / 3.847 / 284.7% | 234.90% / −17.40% / 3.856 / 285.3% |
| ladder_match | 229.91% / −17.13% / 3.936 / 295.4% | 242.41% / −17.83% / 3.936 / 298.4% | 246.27% / −17.95% / 3.943 / 299.2% | 215.04% / −17.12% / 3.795 / 272.9% | 224.63% / −18.18% / 3.780 / 275.1% | 228.78% / −18.24% / 3.791 / 275.9% |
| ladder_guard | 229.13% / −17.12% / 3.931 / 293.5% | 241.58% / −17.82% / 3.932 / 296.5% | 245.41% / −17.95% / 3.939 / 297.1% | 213.88% / −17.11% / 3.787 / 269.6% | 223.96% / −18.17% / 3.777 / 273.2% | 228.00% / −18.24% / 3.787 / 274.1% |

baseline 六行与父代理 `b2_acceptance/reference_results.json` / `reference_daily.parquet` 逐日一致（< 1e−12）。
两个分层配置在全部 6 个条件下都差于 baseline（ladder_match：CAGR −3.7 ～ −6.5 pp、DD 差 0.2 ～ 0.9 pp、
sharpe_full −0.02 ～ −0.07、REP 低 8.7 ～ 10.0 pp、最差月更差），
即"用 0.15/0.30 组合替代 0.20"在这套口径下不改善收益，也没有换来回撤；guard 再加静态尾部约束后更差。

## 覆盖与缺口

512 个目标入场（2 流 × 2 slip）：ladder_match 替换 190（37%），ladder_guard 替换 166（32%，guard 拒绝 24）；
其余回退原交易，原因全部是**真实 Delta 缺失**：`l15` 158 + `l20` 4 / `l15` 160（两条流各自），
全部发生在该腿 bid = 0（免费档 EOD 无 Greeks，`chain.py` 反解不出 Δ）的入场；`gap_evidence.csv` 逐笔记录缺哪条腿与当时 bid。
只用短腿 Δ 的"代理解"可解率近 100%，仅作为缺口证据记录（`results.json.delta_gap_summary`），不产生任何权益结果。
连续解在可解处残差 ≤ 4.6e−13（risk）、≤ 1.2e−16（Δ），权重均为正（均值 w15≈0.69、w30≈0.31）。
整数取整偏差单列（`integer_deviation.csv`）：$25k 中位相对 risk 偏差 0.08%、最大 2.3%，31/95 个入场出现某档不足 1 张；
$1M 最大 0.05%。分层组合按分数单位计量，不宣称整数完全匹配。

## 测试

`test_run.py` 11 项全绿（`--full` 再跑整条流水线逐行比对）：baseline 与独立重放 + 父代理 reference 逐日一致、
g01 面板与 final 缓存逐笔同日期/到期/行权价/费用路径、连续解 risk/Δ 残差、缺失/奇异/负权重/到期不一致回退且原交易逐字保留、
输入 Trade 与共享面板不变、改未来 pnl 不改入场选择与权重、压力公式边界与 guard 一致性、results.json 结构、禁网、无 scratch 依赖。
