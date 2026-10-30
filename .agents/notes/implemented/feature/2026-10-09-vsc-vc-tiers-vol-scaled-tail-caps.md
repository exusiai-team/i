# Agent Note: VSC15 / VC2——平静时放宽小跌情景的尾部上限，没过进步标准、由用户决定收

Status: implemented

## Problem

[尾部上限随波动放宽](../../rejected/feature/2026-10-09-vol-scaled-tail-caps.md)（第 6 轮，`intraday/s25_capvol.py`）按事先定的 4 条进步标准判否：
VS15 版只差向前滚动最差一折回撤深 0.4pp，V2 版只差保留段 Calmar 低 0.11，其余条件都过，L Calmar 6.02 / 5.47 都高于现行最佳。
是否越过事先定的标准是用户的决定；用户 2026-10-09 选了"VS15 与 V2 两个版本都收"。那篇否决笔记记的是标准的判定，保持不变；这篇记收档这个决定。

## Decision

`strategy.py` 加两档候选（不是默认档，`DEFAULT_TIER` 是 VS15）。按实盘顺序抢额度后的数字与评审结论见[额度顺序对齐实盘](../../implemented/bug-fix/2026-10-09-l-basis-quota-order-follows-entry-time.md)：

- `TIERS["VSC15"] = TIERS["VS15"]`、`TIERS["VC2"] = TIERS["V2"]`；定仓（`VOL_SIZE`）同 V 系，尾部情景与基础上限同 R15 / R2。
- `CAP_VOL = {"VSC15": (0.047, 1.25), "VC2": (0.08, 1.5)}`，`cap_mult(tier, rv)` 返回与 `tail_scen(tier)` 等长的倍数：
  情景里 IWM、SPY 跌幅都 ≤ thr 时为 clip(τ / rv, 1, hi)，其余为 1；τ 用 `VOL_SIZE[tier][0]`（0.1763），rv 同 `vol_mult`（前一交易日为止的 `rv20`）。
  这两组 (thr, hi) 是 s25 在终选训练段（2020-12 → 2025-09）上按 Calmar 挑出的，不另调。
- 实盘：`plan.py` 在算出当天的尾部上限后乘 `cap_mult`，VSC15 / VC2 必须传 `rv20`（缺了报错，与 V 系定仓同一个输入）。
- 回测：`unified.cap_scale(tier)` 是 `R3.portfolio` 的 `cap_scale` 钩子，`unified.run_tier` 与 `u_long_select.eval_job` / `tail_job` 都带上；其余档返回 None，结果逐位不变。

## 核对

- `U_EXEC=L intraday/s15_lbasis.py` 重跑：VSC15 71.3% / −11.8%（Calmar 6.02，625 笔）、VC2 95.1% / −17.4%（5.47，619 笔），与 s25 的 wf 行逐位相同；其余 19 档的行不变。
- `plan.py --replay 2026-09-18`（周五）：IWM 周五→周二 VSC15 13 张对 VS15 10 张、VC2 20 张对 V2 13 张，差别全在"尾部预算把 N 张削到 M 张"那一步。

## Alternatives considered

- **维持否决（我推荐的选项）**：守住事先定的标准，最差一折回撤是硬条件；这个做法本质是平静期加杠杆，代价在同跌 3% 的尾部，是 L 全段与 3 折都看不到的地方。用户没选。
- **只收 VS15 版**：VC2 的三折训练段都挑"不放宽"，向前滚动与 V2 完全相同，样本外证据只有保留段（而且 Calmar 略低）。用户选了两档都收。
- **把放宽写进 VS15 / V2 本身**：会改掉现行候选档的定义和已有的榜单数字；分开成新档，原档仍可对照。

## Consequences

- 榜单前五变为 VSC15 6.02、VS15 5.79、VC2 5.47、V2 4.90、V15 4.85，准入线从 V1 的 4.12 升到 V15 的 4.85。
- 代价：同跌 3% 在场亏损 VSC15 −31%（VS15 −25%）、VC2 −49%（V2 −38%）；同跌 12% 不变（−50% / −65%），一票否决线不受影响。
  波动从极低突然跳升的周末（2024-08 那类）正是放宽最多的时候。
- 这两档是本系列第一次在进步标准判否后由用户收档；之后的轮次仍按同一标准判，判定与收不收分开记。
- 2026-10-10 起 VSC15 / VC2 在新框架下的实现是 `IB2/strategy/vsc15.py`、`vc2.py`，按真实报价重跑的数字在 `IB2/RESULT.md`，见[统一回测框架](../architecture/2026-10-10-ib2-scripts-unified-backtest-framework.md)。
