# Agent Note: 删除 FWD 段，评估终点截到 OOS 终点

Status: implemented

## Problem

[评估规范](2026-10-09-evaluation-spec-is-oos-fwd.md)把数据分成 IS / OOS / FWD 三段，FWD 只报不判。同日上午[不等 FWD 做决定](2026-10-10-strategy-decisions-without-fwd.md)已经让策略决定不再参考 FWD，但这一段仍在 `windows.SEGMENTS`、s26 榜的 FWD 列、README 和 `e17_fwd.py` 的并排表里。全段曲线也一直画到 2026-10-07，比 OOS 终点多出两周。

结果是 FWD 仍然会被人拿来下判断（issue #58 的策略评估就写了"FWD 只有 2 周 +0.8%"）。用户 2026-10-10 的要求是："彻底删掉 FWD，我们不看 FWD 的情况。"

## Decision

- `explore/windows.py` 只有两段：IS 2020-12-01 → 2025-09-24，OOS 2025-09-25 → 2026-09-23（永久固定）。`FWD_START` 和 `SEGMENTS["FWD"]` 已删除。
- `DATA_END = LAST_OPEN = OOS[1]`（2026-09-23）。全段曲线 = S0 → OOS 终点。之后的开仓在 `r3_gapaware.portfolio` 里剔除。
- 曲线停在终点那天。账户层逐日盯市，所以终点时还在场的单按当天报价计值，不用之后的数据结清。OOS 段一直就是这样记的。
  - 唯一例外：逐笔统计（`done` 里每笔的 `total`）仍是这笔单的完整结果，终点前几天开的单会用到 OOS 之后的报价结清。只报账户曲线的结论不受影响。
- 硬盘上的原始数据可以比终点更晚，回测不读之后的日子。数据也不再往后补。
- 已删除：
  - `s26_spec` 的 `FWD_ret` / `FWD_n` 两列；
  - README 的"FWD 收益"列、"FWD 并排"说明和三段窗口的描述；
  - `intraday/e17_fwd.py` 及其全部输出；
  - e1 / e2 / e3 / e4 / e9 / e13–e16 / e18 / `opt/monitor.py` 里的 FWD 段与标签。
- e13 实盘一致性改为只回放 OOS。
- README 榜单由 `s26_spec.csv` 与 `e6_cap1m.csv` 逐格生成，$1M 一列全部改在本机同一份数据上跑。此前 README 有几行（L15、I 系、R2、B4G、B4XG）没跟上入库的 `s26_spec.csv`，这次一并对齐。
- 不再有完全干净的样本段。过拟合靠两道闸挡住：变体登记（`trials.csv` 进 DSR 的 N），以及"改动要有与样本无关的理由"这条底线（见[不等 FWD 做决定](2026-10-10-strategy-decisions-without-fwd.md)）。

## Alternatives considered

- **只删 FWD 段和列，全段曲线仍画到 2026-10-07**：改动最小，README 只删一列，其余数字不动。没选它的原因是全段年化、Calmar、$1M 列和去漂移年化里仍然含着那两周，等于还在看 FWD。用户在两个选项里选了"全段也截到 OOS 终点"。
- **终点仍是 OOS 终点，但 `LAST_OPEN` 往前推 7 个交易日，让在场的单都在终点前结清**：这是原规范处理 FWD 终点的办法（避免最后几天只记浮动盈亏）。没选它，是因为它会少开 OOS 最后一周的单，OOS 段的数字跟着变；而 OOS 段本来就是"终点按当天报价计值"，全段跟它保持一致更简单。
- **继续保留 FWD、只报不判**：这是 10-10 上午的状态。它的好处是保留了唯一没看过的数据，可以事后看看。没选它，是因为它不进任何决定，留在榜上只会被拿来下判断（#58 已经出过一次），用户明确不要。

## Consequences

- **收益**：
  - 榜单、全段曲线和逐年数字只来自 IS / OOS，不会再有人拿 FWD 下结论。
  - 窗口定义少了一段，`DATA_END` 不再随数据下载移动，延长数据的例程不再需要。
  - README 榜单与入库 csv 逐格一致。
- **代价**：
  - 没有一段完全没看过的数据来检验后续改动。
  - 2026-09-24 以后的真实行情不进任何评估。
  - 二.5 各条和旧笔记里引用的全段数字终点多为 2026-10-07，不能与新榜直接比。
- **重访信号**：
  - 若以后要用新数据做真正的样本外检验，应当新开一段，并事先登记规则，不要恢复"只报不判"的 FWD。
  - 若改动需要比 OOS 更晚的行情（例如检验某个只在新数据里出现的机制），先在 issue 里拍板再动 `windows.py`。

## Verification

- 删前后 `s26_spec.csv` 的 IS / OOS 年化、回撤、笔数，同跌 3% / 12%，分数，带与名次逐位相同。
- 全段小幅变动：VS15 62.4% → 62.5%，Calmar 4.76 不变；$1M 65.5% → 65.6%。
- 复现：在干净检出上按 `panel.py IWM SPY RUTW`（另加 `--extra`）→ `ISIG_MINS=1330,1550 isig.py 3` → `S9_ENTRIES=15:50 s9_spy.py paths` → `s12_resel.py build 3` → `l_spy1550.py build 3` → `U_EXEC=L s15_lbasis.py` → `U_EXEC=L s26_spec.py` → `e6_cap1m.py` 重跑（约 3 分钟，`THETADATA_TIER=value`）。
- `git grep -n FWD -- IB2` 只剩讲"删除 FWD"的说明和历史引述（`strategy.py`、`e19_decide.py` 文件头）。
