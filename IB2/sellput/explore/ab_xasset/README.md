# ab_xasset：唯一口径 U 与 README 二.5 的数字

README 二.5（IWM/SPY 按星期几的 put 价差组合）的全部回测数字都按唯一口径 U 在这里重跑；另有跨标的验证（README 二.5 的"跨标的验证"表）。
2026-10-08 清理后只留现行档位要用的脚本；否决方向的研究脚本与输出见 [代码清理笔记](../../../../.agents/notes/implemented/architecture/2026-10-08-sellput-code-cleanup.md)。

运行（本目录，`python -B <脚本>`，只读本地缓存；新环境先跑 `u2_rebuild_caches.py`）：

| 脚本 | 用途 / 产出 |
|---|---|
| `common.py` | 公共层：路径、标的表、`yf_daily` 只读已有日线 |
| `unified.py` | U 的定义与 `run` / `run_tier`；直接运行 → `out/unified.csv`（全部档位 × 6 个条件） |
| `r3_gapaware.py` | U 引擎：`build`（含 RUTW 补位）、`portfolio`（账户循环、尾部预算、`cash` 利息钩子） |
| `gapfill.py` | IWM 周二到期挂牌前用 RUTW 补位的流（`FILL_SLOTS`、`first_iwm`） |
| `expiry_rule.py` | IBKR 到期处理（U 用 `min_0.0025`：收盘前只买回短腿的成本） |
| `transfer.py` | 面板读取与 `opt/r1_robust/lib` 的接线；直接运行 → `out/transfer.csv`（A / B2 换标的、Δ × 宽度扫描） |
| `u_readme.py` | README 二.3 / 二.5 的全部数字 → `out/u_readme_{cond,year,pairs,boot,tail,rules,start,xfer}.csv` |
| `unified_g.py`、`unified_nb.py` | B4XG / B4LG 对照；G 系 m 网格与邻域 → `out/unified_g.csv`、`out/unified_mgrid.csv`、`out/unified_nb.csv` |
| `u_chain.py`、`u_kcheck.py`、`u_select.py` | 比例、倍数、尾部上限在 U 上重选（README 二.5"比例、倍数、上限在 U 上重选"） |
| `realperf.py` | 按周重抽（`boot`，`u_readme.py` 调用）；样本见过的罗素 ≥ 3% 跳空次数 → `out/realperf_tails.csv` |
| `entry_scan.py`、`cpi_dates.csv` | 开仓门槛的长历史预筛（RESULT.md 已否方向"开仓择时"）→ `out/entry_scan*.csv` |
| `u3_cash.py` | 闲置现金按 IBKR 规则计息（RESULT.md 已否方向"闲置现金利息"）→ `out/u3_cash.csv` |
| `u_long.py` | 2020 起的长 EOD（ThetaData Value，`data/extra/option_eod/`）按 U 重跑 C80G / B4G / B4XG（README 二.5"2020 起的长 EOD"）→ `long/u_long_{cond,year,dd,stream,tail}.csv`；先 `THETADATA_TIER=value python -B panel.py IWM SPY RUTW` 建 `long/panel_*.pkl`（不入库） |
| `u_long_select.py` | 在长 EOD 上重选（README 二.5"在长 EOD 上重选"）：保留段 2025-09-25 起、3 折向前滚动，每段先选 Δ × 宽度再爬山配比例；参数 无 / `r2` / `r3` = 第 1 / 2 / 3 轮（采用 `r3`），`tail` 只重跑第 1 轮的账本尾部 → `long/u_long_select[_r2\|_r3]_{grid,climb,eval,tail}.csv`、`.json`（`THETADATA_TIER=value`，每轮约 5 分钟） |
| `u_long_refine.py` | 在第 3 轮上一次改一处（README 二.5"在长 EOD 上继续改进"）：变体用 `U_VARIANT=<变体> python -B u_long_select.py r3` 跑（`logs/run_refine.sh` … `run_refine4.sh`，含资金效率打分 `eff` 与分级尾部上限 `grade`；wide 先 `panel.py IWM SPY RUTW --extra` 建 `long/panel_<SYM>_x.pkl`），本脚本汇总并跑新旧各半 → `long/u_long_refine_{summary,blend}.csv` |
| `panel.py SYM ...` → `cells.py` → `analyze.py` | 跨标的验证：`out/panel_<SYM>.pkl` → `out/trades.parquet` → `out/report.md`、`out/t*.csv` |
| `u2_rebuild_caches.py` | 新环境重建 `opt/out/trades/` 交易缓存 |

数据：`download/thetadl.py option-eod`、`download/yfdata.py`；`opt/_enriched/{IWM,SPY,QQQ,SPXW}_dte14.parquet` 与 `RUTW_dte7.parquet` 用
`python -B -c "import common as C, books; [books.enriched(s, C.UNIVERSE[s][0]) for s in ('IWM','SPY','RUTW','QQQ','SPXW')]"` 建（到期买回盘口；QQQ、SPXW 只有 `u_readme.py` 的换标的一步要）。
多进程脚本（`unified.py`、`u_readme.py` 等）在 Linux 上用 spawn 跑，fork 会卡住。
`THETADATA_TIER=value` 时 `common.PANELS` 指向 `long/`、`opt/data.ENRICHED` 指向 `opt/_enriched_value/`，免费档的 `out/` 面板与 `_enriched/` 不受影响；`gate_lib` 的日历仍读免费档的交易缓存（长窗口不用它，`u_long.py` 用 NYSE 交易日）。
