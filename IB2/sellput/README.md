# sellput：代码与用法

卖价外 put / put credit spread 的研究代码。结果（榜单、各策略的设定与数字、已否方向）在 [IB2/RESULT.md](../RESULT.md)，口径、门槛与推进流程在 [IB2/AGENTS.md](../AGENTS.md)。

## 复现榜单

在 `explore/` 下按顺序跑（`THETADATA_TIER=value`、`PYTHONIOENCODING=utf-8`；全程约 10 分钟，exit 0 才算完成）。从零重建也是这条链（[#58](https://github.com/silverwolfxai/i/issues/58)）：

| 目录 | 命令 | 产出 |
|---|---|---|
| `ab_xasset/` | `python -B u2_rebuild_caches.py` | 回测缓存 |
| `ab_xasset/` | `python -B -c "import common as C, books; [books.enriched(s, C.UNIVERSE[s][0]) for s in ('IWM','SPY','RUTW')]"` | `opt/_enriched_value/` |
| `ab_xasset/` | `python -B panel.py IWM SPY RUTW`，再加 `--extra` 跑一遍 | `ab_xasset/long/panel_*.parquet` |
| `intraday/` | `python -B iq.py prep IWM`；`IQ_PROCS=1 python -B iq.py prep SPY` | 分钟报价研究缓存 `intraday/cache/` |
| `intraday/` | `ISIG_MINS=1330,1550 python -B isig.py 3` | 訊號面板 |
| `intraday/` | `S9_ENTRIES=15:50 python -B s9_spy.py paths` | SPY 周四流路径 |
| `intraday/` | `python -B s12_resel.py build 3`；`python -B l_spy1550.py build 3` | IWM 13:30、SPY 15:50 成交表 |
| `intraday/` | `U_EXEC=L python -B s15_lbasis.py` | `out/s15_lbasis_L.csv`、`out/s15_tail_L.csv` |
| `intraday/` | `U_EXEC=L python -B s26_spec.py` | `out/s26_spec.csv`（榜单）、`out/s26_pairs.csv`（配对检验） |
| `intraday/` | `python -B e6_cap1m.py` | `out/e6_cap1m.csv`（$1M 一列） |
| `opt/` | `python -B -m unittest test_plan.py`；`python -B plan.py --tier VS15 --replay 2026-10-02`；`python -B monitor.py` | 实盘出单自检 |

RESULT.md 的榜单由 `s26_spec.csv` 与 `e6_cap1m.csv` 逐格生成，不手改数字。

## 实盘执行

默认档已换成 **IWMWG60**（用户 2026-10-13 定，见 RESULT.md）。它的出单与对账用 `explore/i97/paper.py`（`ticket 日期 --equity 权益` 列出当天会下的单，`compare 成交.csv` 与回测对账；与回测同一套代码）。

下面是旧链的出单工具 `explore/opt/plan.py`，只覆盖 VS15 及更早各档，一天两次，`strategy.DEFAULT_TIER` 仍是 VS15：
- 美东 13:30 `plan(..., mode="open")`：开 IWM 流的新仓（`strategy.ENTRY_TIME`）和止盈 GTC 单。门槛用"此刻的 VIX、VIX3M 或前一交易日收盘值任一通过"，要传 `vix`、`vix3m`、`vix_prev`、`vix3m_prev`；尾部预算的 `spots` 传此刻的 IWM、SPY 价。
- 美东 15:50–15:55 `plan(..., mode="close")`：到期日处理——现价在两行权价之间或离短腿不到 0.25% 的价差只买回短腿（`close_before_expiry`），两腿都价内的任其行权对冲（`settle_at_expiry`）；
  收盘停损（`stop_close`，持仓要带开仓日 `opened`，开仓日之后、到期前买回成本 ≥ 3 × 权利金就整组平）；以及 SPY 流的新仓（SPY 分钟报价 2022-01 起，开仓越早越差，13:30 在选参段与向前滚动 3 折都输 15:50，S14）。
- 其他档用 `--tier` 选，同样按这两步跑。有尾部预算的档（R、I 系与 B4G、B4XG 等）还要传入全部在场仓位（`open_positions`）和当时的 IWM、SPY 价格（`spots`），尾部预算削减会写进 `skip`；C80G 不用。
- V、VS、VSC15 / VC2 另传 `rv20`（前一交易日收盘为止 IWM、SPY 20 日已实现波动的平均，`strategy.rv20` 从收盘价算），单笔比例乘 `strategy.vol_mult`，VSC15 / VC2 的尾部上限另乘 `strategy.cap_mult`；`--replay` 自动从日线算。
- 回放核对：R1、R2、I1、I2 在 2026-09-17 / 18 / 21 正常出单，收盘停损与门槛用手造持仓核过；B4G、B4XG、C80G 在 2026-09-18 正常出单；2026-08 → 09 的 12 个开仓日 `plan` 与回测逐单张数一致（B4、B4L、A5）。

## 代码

| 位置 | 对应 |
|---|---|
| `margin.py`、`options.py`、`margin_<T>.ipynb`、`bt_<T>.ipynb` | 老K CSP 验证 |
| `spread.py`（`FINAL`）、`spread_SOXL.ipynb`、`make_notebooks.py` | SOXL `spread.FINAL` |
| `explore/weekend/` | 计划 C（本地目录，不进 git） |
| `explore/soxl_timing/` | SOXL C + W1（`u2_select.py`、`u2_wrap.py` 与它们用的 `s02` / `s05` / `s09` / `s10` 库，[报告](explore/soxl_timing/u2_REPORT.md)） |
| `explore/spread/` | SOXL 的 L 回测（`l_long.py`，股价预检 `l_long_probe.py`；输出 `l_long_*.csv`），以及老K CSP、`spread.FINAL`、C + W1 按 U 的重跑与选参（`u2_oldk.py`、`u_expiry.py`、`u_combo.py`、`u2_final_grid.py`、`u2_cands.py`、`u2_filters_ladder.py`、`u2_neighborhood.py`、`u2_sizing.py`） |
| `explore/opt/`（`strategy.py`、`plan.py`、`tail.py`） | IWM / SPY 各档（[RESULT.md](../RESULT.md)）的档位定义、实盘出单、尾部预算；其余是回测底层（`final.py`、`bt.py`、`books.py`、`chain.py`、`g_lib.py` 等） |
| `explore/opt/r1_robust/`、`explore/opt/b2_gate_research/gate_lib.py` | 回测引擎底层：流定义、成交与门槛、日历（`lib.py`、`gate_lib.Offline`）与邻域抽样（`robust.draws`） |
| `explore/ab_xasset/` | L 与 U 的引擎（`unified.py`、`r3_gapaware.py`、`gapfill.py`、`expiry_rule.py`）；2020 起的长 EOD（`u_long.py`，面板在 `long/`）、在长 EOD 上重选与继续改进（`u_long_select.py`、`u_long_refine.py`；`U_EXEC=i1330` 即 L 的 IWM 13:30 执行）；U 下的 README 旧数字与重选（`u_readme.py`、`u_chain.py`、`u_kcheck.py`、`u_select.py`、`unified_g.py`、`unified_nb.py`）、跨标的验证（`panel.py`、`cells.py`、`analyze.py`、`transfer.py`）、按周重抽与尾部次数（`realperf.py`）、开仓择时预筛（`entry_scan.py`）、闲置现金利息（`u3_cash.py`）；新环境先跑 `u2_rebuild_caches.py`。见目录里的 [README](explore/ab_xasset/README.md) |
| `explore/intraday/` | IWM 1 分钟报价的研究缓存（`iq.py`）、盘中路径面板（`ipaths.py`）、盘中版回测（`isim.py`）、平仓规则（`rules.py`）、IWM 13:30 成交表（`s12_resel.py build`）、SPY 15:50 成交表（`l_spy1550.py build`，完整 L 执行）、L 榜（`s15_lbasis.py`）、评估规范的分段表与配对检验（`s26_spec.py`，RESULT.md 榜单的来源）与 S1–S25 实验脚本。见目录里的 [README](explore/intraday/README.md) |
| `explore/windows.py` | 旧链的 IS / OOS 窗口（新框架的口径常量在 `IB2/scripts/spec.py`）；试验登记表已移到 `IB2/trials.csv` |
| `explore/theta_value/`、`explore/futu1m/` | ThetaData Value 批量下载（`run.py`）、富途 1 分钟 K 线的下载基准与核对（不属于策略） |
| `test_sellput.py`、`test_spread.py` | 离线单测 |

2026-10-08 起只留现行策略要用的代码：否决方向的研究脚本、合成定价（`explore/synth/`）、多收益源（`explore/multi_engine_research/`）与它们的输出都已移除，清单与取回方法见[代码清理](../../.agents/notes/implemented/architecture/2026-10-08-sellput-code-cleanup.md)。
复现命令在各笔记的 Verification / 测试一节；笔记里提到的已删脚本按上面的方法取回。
