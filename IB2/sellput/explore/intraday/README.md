# intraday：用 1 分钟期权报价检验开平仓时点（IWM，SPY 2025 起）

数据：ThetaData Value 的 IWM 1 分钟 NBBO（2021-06 起，`data/extra/option_quote_1m/underlying=IWM/…/IWM_quote_1m_0930-1600_dte10_*.parquet`，
HF bucket `silverwolf-x/i` 的 `extra/`）；SPY 1 分钟 NBBO 只有 2025-01 起（S9 用），其余实验里 SPY 流仍是 EOD；IWM 周度到期挂牌前的 RUTW 补位单没有分钟数据，也仍是 EOD。
口径：唯一口径 U（`ab_xasset/unified.py`），只把 IWM 流的成交换成盘中版；档位定义不改（现行档 `strategy.TIERS`，新档读 `ab_xasset/long/u_long_select_r3.json`）。

运行（本目录，`THETADATA_TIER=value`；先按 `ab_xasset/u_long.py` 的说明建长面板，并跑 `ab_xasset/u2_rebuild_caches.py`）：

| 脚本 | 用途 / 产出 |
|---|---|
| `iq.py prep IWM`（SPY 用 `IQ_PROCS=1`） | 原始分钟报价 → `cache/IWM_<YYYYMM>.parquet`（到期 ≤ 7 天、行权价窄带、float32）；`Day` 给某天某分钟的链、平价远期与 Δ |
| `ipaths.py grid` / `entry` / `entry2` | 盘中路径面板 → `out/paths_<kind>_IWM.pkl`：开仓分钟按当时的链选腿，逐分钟记两腿 bid / ask 到到期日 16:00 |
| `isim.py` | 路径 → `bt.Trade`（到期日 15:50 按 IBKR 规则买回短腿）；`swap` 在 U 的成交里换 IWM 单；`run` = 盘中版 U；`gate_days` 门槛按开仓日 / 前一日收盘 |
| `rules.py` | 平仓规则：到期日定时平、亏损倍数止损、标的触价、止盈、开盘缺口 |
| `s1_exec.py` | 执行核验：逐笔、逐档 EOD vs 盘中 → `out/s1_{trades,streams,tiers}.csv` |
| `s2_entry.py` | 开仓时点 09:45 → 15:59 → `out/s2_{stream,tiers}.csv` |
| `s3_exit.py` | 平仓规则、向前滚动选参 → `out/s3_{stream,pick,summary}.csv` |
| `s4_expiry.py` | 到期日买回的判断分钟与带宽 → `out/s4_expiry.csv` |
| `s5_regime.py` | 只在弱势情境（VIX ≥ 20 / IWM < 50 日线）启用止损 → `out/s5_regime.csv` |
| `s6_midday.py` | 午后开仓的稳健性（门槛未来信息、细网格、slip 1.0、按周重抽、逐档） → `out/s6_{stream,tiers,boot}.csv` |
| `isig.py` | 訊號面板：10:00 → 15:50 每 10 分钟各一笔 + 该分钟的盘中特征与 Δ 止损结果 → `out/sig_IWM.parquet`、`out/sig_trades_IWM.pkl` |
| `s7_signal.py` | 按訊號择时开仓 / 跳过、岭回归、Δ 止损，向前滚动与按周重抽 → `out/s7_{policy,pick,boot,dstop}.csv` |
| `s7_tiers.py` | 6 档在訊號政策下的 U 回测（门槛逐笔判断 `gate_ok`）→ `out/s7_tiers.csv` |
| `s8_cands.py` | PR #15 改进轮候选（`U_VARIANT=wide+eff+stop2+grade` 稳健、`U_VARIANT=stop2` 进取 放大；加 `S8_SRC=lev` 跑稳健候选 × 1.5 / 2）在 EOD / 15:50 / 13:30 下 → `out/s8_<变体>.csv`（先跑 `ab_xasset/panel.py IWM SPY RUTW --extra`） |
| `s9_spy.py paths` / `stream` / `tiers` | SPY 周四流在 10:00 → 15:50 各分钟开仓（2025-01 起），收盘止盈 / 挂单止盈 × 收盘 2 倍停损；逐笔对 EOD 与 R1 / R15 / R2 的 U 回测 → `out/s9_{stream,tiers}.csv` |
| `gex.py SPY IWM` | 开盘前已知的持仓量特征（做市商净 gamma、零 gamma 翻转点、put / call 持仓比）→ `out/gex_<SYM>.parquet`（要 `opt/_enriched_value/<SYM>_dte50.parquet`） |
| `s10_gex.py quint` / `wf` | 持仓量特征对 R1 的 4 条流（EOD，2020-12 起）分组收益、向前滚动跳过规则 → `out/s10_{quint,wf}.csv`（`tiers` 把选中的规则放进 U 回测，没有规则通过所以没跑） |
| `s11_r1sig.py` | R1 的 3 条 IWM 流、基准 13:30：S7 政策 + 盘中期限结构 `ts_iv` + 持仓量跳过，向前滚动与按周重抽 → `out/s11_{policy,pick,boot}.csv` |
| `s13_exit.py paths\|run` | R1 的 3 条 IWM 流 13:30 开仓路径 → `out/paths_r1_1330_IWM.pkl`；全部平仓规则 + 收盘止盈对现行收盘 2 倍停损，向前滚动 → `out/s13_{stream,pick,summary}.csv` |
| `s12_resel.py build` | IWM 网格（4 个开仓位 × 36 格）13:30 成交表 → `out/i1330_IWM.pkl`；`U_VARIANT=wide+eff+stop2+grade U_EXEC=i1330 python -B ../ab_xasset/u_long_select.py r3` 在 13:30 执行下重跑选档 → `ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade_i1330_*` |
| `l_spy1550.py build` | SPY 网格（4 个开仓位 × 35 格，周五→周二为 S22 所加）15:50 成交表 → `out/i1550_SPY.pkl`（2020-01 起的日历）；`U_EXEC=L` 时 `u_long_select` 先换 IWM 13:30、再换全部 SPY 流 15:50，`U_VARIANT=wide+eff+stop2+grade U_EXEC=L python -B ../ab_xasset/u_long_select.py r3` → `ab_xasset/long/u_long_select_r3_wide+eff+stop2+grade_L*` |
| `s15_lbasis.py` | 唯一口径 L 的 IWM / SPY 榜单：`u_long_select`（`U_EXEC=i1330`）引擎 + SPY 周四流 15:50 换单，R / I 系与旧档 → `out/s15_{lbasis,tail}.csv`（先 `s12_resel.py build`、`S9_ENTRIES=15:50 s9_spy.py paths`）；`U_EXEC=L` 时按完整 L 执行（全部 SPY 流 15:50）并加 L / E1 / V 档 → `out/s15_{lbasis,tail}_L.csv`（先 `l_spy1550.py build`） |
| `s16_lsel.py` / `cond` | R / I / L 三种选法与各折集成（E_L、E_ALL）× 1 / 1.5 / 2 倍，在完整 L 下向前滚动、全段、同跌、去最好一笔 / 一周 → `out/s16_{wf,full,tail}.csv`；`cond` 补滑价 × 本金与逐年 → `out/s16_{cond,year}.csv` |
| `s17_exec.py limit\|tranche\|stream\|partial` | R1 的 3 条 IWM 流的执行细节：挂单开仓（对手价 / 中价两种成交口径）、分批开仓、按流挑平仓规则、分批平仓，向前滚动 → `out/s17_*.csv`（先 `s13_exit.py paths`、`isig.py`） |
| `s18_invvol.py` | L 系按波动反向定仓（当天新单 × clip(τ / X, 0.5, 1.5 / 2.0)，X = 前一交易日 VIX 或 IWM、SPY 20 日已实现波动，τ = 训练段中位数）：向前滚动、全段、保留段、逐年、同跌、去最好一笔 / 一周 → `out/s18_{wf,full,tail}.csv` |
| `s19_vsel.py` | V 系的比例在选档里就带定仓重选（`U_VARIANT=wide+eff+stop2+grade+ivol U_EXEC=L ../ab_xasset/u_long_select.py r3`）对不重选 → `out/s19_{wf,full,tail}.csv` |
| `s20_volest.py` | V 系换波动估计（rv10 / rv20 / rv60、max(rv5, rv20)、EWMA，另加每折训练段挑）→ `out/s20_{wf,full,pick}.csv` |
| `s21_tsover.py` | V 系再叠前一交易日 VIX / VIX3M 倒挂减仓 / 不开 → `out/s21_{wf,full,pick}.csv` |
| `s22_sf2.py` | 选档加 SPY 周五→周二开仓位（`U_VARIANT=wide+eff+stop2+grade+sf2 U_EXEC=L u_long_select.py r3`）后重选，不定仓 / V 系定仓 × 1 / 1.5 / 2 对现行比例 → `out/s22_{wf,full,tail}.csv`；VS 系的来源 |
| `s23_condor.py [build]` | 持有到期的流同到期加卖 call 价差（铁鹰）：`build` 在 IWM 13:30 / SPY 15:50 按当时的链选 call 翼（Δc 0.10–0.25、宽 1%）→ `out/i_callwing.pkl`；评估对 VS1 / VS15 / V2 → `out/s23_{wf,full,pick,tail}.csv`（否决） |
| `s24_trim.py` | 选档爬山目标改成去掉最好一年（`U_VARIANT=wide+eff+stop2+grade+sf2+trim U_EXEC=L u_long_select.py r3`），V 系定仓 × 1 / 1.5 / 2 对 VS 与 V 系 → `out/s24_{wf,full,tail}.csv`（否决） |
| `s25_capvol.py` | 平静时按波动放宽小跌情境的尾部上限（情景跌幅都 ≤ thr 时上限 × clip(τ / rv20, 1, hi)，经 `unified.run(cap_scale=...)`），对 VS1 / VS15 / V2，每折训练段挑 → `out/s25_{wf,full,pick,tail}.csv`（旧标准判否，用户破例收为 VSC15 / VC2） |
| `s26_spec.py` | 评估规范下的各档表：IS / OOS（窗口读 `../windows.py`）、IS 同跌 3% / 12% 与尾部带、分数、同带配对检验（分块 bootstrap + 按 `IB2/trials.csv` 打折）、去漂移年化 → `out/s26_{spec,pairs}.csv`（先 `U_EXEC=L s15_lbasis.py`）；IB2/RESULT.md 榜单的来源 |

只为 L 重建时（从分钟原始数据起，本机约 3 分钟）：`iq.py prep IWM` → `IQ_PROCS=1 iq.py prep SPY` → `ISIG_MINS=1330,1550 isig.py 3` → `S9_ENTRIES=15:50 s9_spy.py paths` → `s12_resel.py build 3` → `s15_lbasis.py`（完整 L 再加 `l_spy1550.py build 3` → L 选档 → `U_EXEC=L s15_lbasis.py` → `U_EXEC=L s26_spec.py`）；每月延长 `DATA_END` 的完整步骤见[评估规范](../../../../.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md)；
`ISIG_MINS` / `S9_ENTRIES` 只建要用的分钟，缺省仍是全量。`iq.prep` 按 `IQ_CHUNK_DAYS`（默认 7）分块惰性读，SPY 一个月约 3.6 s、峰值 1.9 GB。
`cache/`、`out/*.pkl`、`out/*.parquet` 可重建、不入库；`out/*.csv` 入库。多进程脚本用 spawn。
结论见 sellput README 二.5"盘中分钟报价检验"与 [笔记](../../../../.agents/notes/implemented/testing/2026-10-09-intraday-minute-quote-timing.md)。
