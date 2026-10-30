# sellput：代码与用法

卖价外 put / put credit spread 的研究代码。结果（榜单、各策略的设定与数字、已否方向）在 [IB2/RESULT.md](../RESULT.md)，口径、门槛与推进流程在 [IB2/AGENTS.md](../AGENTS.md)。

## 复现榜单

RESULT.md 的总览由 `IB2/scripts` 框架产出：`python -m scripts evaluate <新> --vs <对照>` 写 `scripts/results.csv` 并重写总览，`python -m scripts result` 只按 csv 重写（见 [scripts/README.md](../scripts/README.md)）。本目录不再生成榜单数字。

## 实盘执行

默认档 **IWMWG60**（用户 2026-10-13 定，见 RESULT.md）的出单与对账用 `explore/i97/paper.py`（`ticket 日期 --equity 权益` 列出当天会下的单，`compare 成交.csv` 与回测对账；与回测同一套代码）。

## 代码

| 位置 | 对应 |
|---|---|
| `margin.py`、`options.py`、`margin_<T>.ipynb`、`bt_<T>.ipynb` | 老K CSP 验证 |
| `spread.py`（`FINAL`）、`spread_SOXL.ipynb`、`make_notebooks.py` | SOXL `spread.FINAL` |
| `explore/weekend/` | 计划 C（本地目录，不进 git） |
| `explore/soxl_timing/` | SOXL C + W1（`u2_select.py`、`u2_wrap.py` 与它们用的 `s02` / `s05` / `s09` / `s10` 库，[报告](explore/soxl_timing/u2_REPORT.md)） |
| `explore/spread/` | SOXL 的 L 回测（`l_long.py`，股价预检 `l_long_probe.py`；输出 `l_long_*.csv`），以及老K CSP、`spread.FINAL`、C + W1 按 U 的重跑与选参（`u2_oldk.py`、`u_expiry.py`、`u_combo.py`、`u2_final_grid.py`、`u2_cands.py`、`u2_filters_ladder.py`、`u2_neighborhood.py`、`u2_sizing.py`） |
| `explore/opt/`（`strategy.py`、`plan.py`、`tail.py`） | 旧链（只读参考）：IWM / SPY 各档的旧档位定义、旧出单工具（只覆盖 VS15 及更早各档）、尾部预算；其余是旧回测底层（`final.py`、`bt.py`、`books.py`、`chain.py`、`g_lib.py` 等） |
| `explore/opt/r1_robust/`、`explore/opt/b2_gate_research/gate_lib.py` | 旧链回测引擎底层：流定义、成交与门槛、日历（`lib.py`、`gate_lib.Offline`）与邻域抽样（`robust.draws`） |
| `explore/ab_xasset/` | 旧链：L 与 U 的引擎（`unified.py`、`r3_gapaware.py`、`gapfill.py`、`expiry_rule.py`）；2020 起的长 EOD（`u_long.py`，面板在 `long/`）、在长 EOD 上重选与继续改进（`u_long_select.py`、`u_long_refine.py`；`U_EXEC=i1330` 即 L 的 IWM 13:30 执行）；U 下的 README 旧数字与重选（`u_readme.py`、`u_chain.py`、`u_kcheck.py`、`u_select.py`、`unified_g.py`、`unified_nb.py`）、跨标的验证（`panel.py`、`cells.py`、`analyze.py`、`transfer.py`）、按周重抽与尾部次数（`realperf.py`）、开仓择时预筛（`entry_scan.py`）、闲置现金利息（`u3_cash.py`）；新环境先跑 `u2_rebuild_caches.py`。见目录里的 [README](explore/ab_xasset/README.md) |
| `explore/intraday/` | IWM 1 分钟报价的研究缓存（`iq.py`）、盘中路径面板（`ipaths.py`）、盘中版回测（`isim.py`）、平仓规则（`rules.py`）、IWM 13:30 成交表（`s12_resel.py build`）、SPY 15:50 成交表（`l_spy1550.py build`，完整 L 执行）、L 榜（`s15_lbasis.py`）、旧评估规范的分段表与配对检验（`s26_spec.py`）与 S1–S25 实验脚本（旧链）。见目录里的 [README](explore/intraday/README.md) |
| `explore/windows.py` | 旧链的 IS / OOS 窗口（新框架的口径常量在 `IB2/scripts/spec.py`）；试验登记表已移到 `IB2/trials.csv` |
| `explore/theta_value/`、`explore/futu1m/` | ThetaData Value 批量下载（`run.py`）、富途 1 分钟 K 线的下载基准与核对（不属于策略） |
| `test_sellput.py`、`test_spread.py` | 离线单测 |

2026-10-08 起只留现行策略要用的代码：否决方向的研究脚本、合成定价（`explore/synth/`）、多收益源（`explore/multi_engine_research/`）与它们的输出都已移除，清单与取回方法见[代码清理](../../.agents/notes/implemented/architecture/2026-10-08-sellput-code-cleanup.md)。
复现命令在各笔记的 Verification / 测试一节；笔记里提到的已删脚本按上面的方法取回。
