# Agent Note: 在修正后的分钟数据上原样重跑 VS 系选档

Status: proposed

## Problem

VS1 / VS15 的流、Δ / 宽和比例，是 `ab_xasset/u_long_select.py r3`（`U_VARIANT=wide+eff+stop2+grade+sf2 U_EXEC=L`）在 SPY 15:50 成交表上选出来的。那份表有[分钟缓存的缺口](../../implemented/bug-fix/2026-10-10-intraday-cache-deep-itm-put-band.md)：spy_thu6 宽 16%、spy_fri5 宽 8% 在暴跌时的亏损被低估。选档的输入是错的。修正后，spy_thu6_d40_w16 在 OOS 的每笔均值已经转负（`intraday/out/e20_index.csv`）。

## Proposal

判定规则已在 [#41](https://github.com/silverwolfxai/i/issues/41) 记录 30 事先登记，结果出来后不改：

- 选法、网格、切分、种子、角色、额度顺序一律不变，只换修正后的成交表，原样重跑。候选为 VS1′ = `FINAL|稳健`，VS15′ = × 1.5。定仓、尾部上限、出场都与现行相同。
- 新选出的流和比例与现行 `_VS1` 相同 → 记录"不变"，结束。
- 不同 → 必须同时满足记录 28 的四条底线才替换现行：
  - $25k 和 $1M 下，IS 与全段的年化和 Calmar 都不低于现行；
  - 同跌 12% 不更深；
  - 有与样本无关的理由（这里是"输入数据有缺口"）；
  - 去掉超额最大的一周之后，Calmar 仍不低于现行。
- 候选登记进 `trials.csv`，按 1 个变体计。

## Alternatives considered

- **只把 spy_thu6 的比例降下来**：改动最小。但这等于在看过的 OOS 上手挑一条流，违反记录 28 第六节；原样重跑才不需要人为挑选。
- **重跑时同时放开网格或换目标函数**：可能选得更好，但这样就成了新的一层调参，数据修正的效果和方法改动的效果分不开。

## Acceptance criteria

- 记录 30 的 3 条判定逐条给出数字（`intraday/e21_reselect.py` 的输出）。
- 采纳时，`strategy._VS1`、README 榜单、单测同步更新；不采纳时，本篇转入 rejected，并写明是哪一条没过。

## Risks

- 重跑选出的比例可能大幅偏向 IWM 周五流，集中度更高（E14 的问题）。底线不检查集中度，这一点只报告。
- 选参段（IS）同样看过这份数据，DSR 的 N 按 1 个变体增加。
