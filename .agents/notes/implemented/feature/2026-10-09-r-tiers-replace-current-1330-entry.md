# Agent Note: 现行档换成 R1 / R15 / R2（稳健候选 × 1 / 1.5 / 2），IWM 流 13:30 开仓

Status: implemented

## Problem

长 EOD（2020-12 起）上现行 C80G / B4G / B4XG 的回撤是 −54% 到 −72%（2021–22 熊市），PR #15 的改进轮给出了稳健候选（资金效率打分 + 扩网格 + 收盘 2 倍停损 + 分级尾部上限），
再把同一组比例 × 1.5 / 2 当进取 / 放大。盘中分钟报价那条线验证过这三档（[盘中分钟报价检验](../testing/2026-10-09-intraday-minute-quote-timing.md) S8），并建议 IWM 流改 13:30 开仓。用户回复"换"。

## Decision

- `strategy.py`：
  - `Stream` 加 `stop`（收盘停损倍数）。
  - 新增 4 条流 `iwm_fri1_d25_w20`、`iwm_mon1_d25_w8`、`spy_thu6_d20_w16`、`iwm_fri2_d20_w2`，与研究里的 `L_f1_d25_w20` 等逐项相同。
  - 新增 `TIERS["R1" / "R15" / "R2"]` 和分级尾部上限 `TAIL_CAP`，情景用 B4X 的 16 个。
  - 新增 `DEFAULT_TIER = "R1"`、`ENTRY_TIME = {"IWM": "13:30", "SPY": "15:50"}`。
  - 旧档全部保留，研究代码要用。
- `plan.py`：
  - 加 `mode`：`open` 在 13:30 开 IWM 流；`close` 在 15:50 做到期处理、收盘停损，并开 SPY 流；`all` 用于演练。
  - 门槛按"此刻值或前一交易日收盘值任一通过"（`vix_prev`、`vix3m_prev`），与回测里的 union 门槛同义。
  - 收盘停损：开仓日之后、到期前，买回成本 ≥ (1 + stop) × 权利金就整组平（`stop_close`）。持仓要带 `opened`。
- `r1_robust/lib.py`：
  - `stream_def` 带上 `stop`。
  - 新增 `trades_of`：流带 stop 时走 `_trades_stop`，与 `g_lib.to_trade` 同一规则。
  - `r3_gapaware.build` 改用 `trades_of`，所以 U 不靠 `U_VARIANT` 环境变量也能跑 R 系。
  - u_long_select 的停损补丁已生效时不重复加。

## Alternatives considered

- **SPY 流也 13:30 开** —— 没有 SPY 分钟报价，13:30 对 SPY 没验证过。维持 15:50，等 SPY 数据。
- **13:30 门槛只看此刻值** —— 回测验证用的是 union（开仓日收盘或前一日收盘任一通过）。实盘 13:30 不知道收盘，用此刻值代替开仓日收盘最接近回测。
- **删掉旧档** —— 研究脚本与对照都按名字引用，保留。

## Consequences

- 默认档从 C80G 变成 R1，`plan.py --tier` 缺省 R1。实盘多了 13:30 一轮，持仓记录要加 `opened`。
- R 系的 IWM 周五→周二流（单笔 0.19–0.38）在 IWM 上 2024-04 前没有、RUTW 上 2023-11 前很少，压力段样本少。
- 保留段回撤比第 3 轮深（13:30：−5.8% / −8.3% / −12.2%）；2022-10 → 2023-09 那一年比第 3 轮赚得少。

## Verification

- 不设 `U_VARIANT`，`U.run(strategy.TIERS["R1" / "R15" / "R2"], ...)` 全段为 29.7% / −8.1%、46.4% / −11.5%、59.7% / −15.6%，与 PR #15 的候选逐位相同。
  C80G、B4G 不变，为 41.1% / −53.9%、66.0% / −65.8%。
- 盘中版 `intraday/s7_tiers.run("R1" …, "fix_1330", rule="cs2")`，IWMI 为 37.8% / −7.6%、58.7% / −11.1%、78.2% / −15.2%，与 S8 相同。
- `plan.py --tier R1|R2 --replay 2026-09-17 / 18 / 21` 正常出单。
- 手造持仓核过三项：
  - 收盘停损：开仓日当天不触发、之后触发。
  - 门槛 union：此刻 31、前一日 25 → 开；两者都 31 → 不开。
  - 模式：`open` 不开 SPY 周四流。
- `test_sellput.py` / `test_spread.py` 缺 plotly，收集失败；改动前也一样，没跑成。
