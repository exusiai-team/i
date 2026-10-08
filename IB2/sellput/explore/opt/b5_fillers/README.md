# b5_fillers：把"只吃余量的末位流"推广到周一 / 周五 / 周四 / 提前平仓

基线 B4（B3 = B2×1.14 + iwm_fri2 末位，`strategy.TAIL_CAP["B4"]`）。全部只读本地缓存、真实 ThetaData EOD 盘口，缓存只写 `out/trades/`。

## 定义（冻结，权重均 w=0.10 = info w 1.0）
| 名称 | 定义 | 放置 |
|---|---|---|
| spy_mon1_w4 | SPY 周一→周二，0.20Δ，宽 4% | B4 之后 |
| iwm_mon3_w4 | IWM 周一→周四（第 3 交易日），0.20Δ，4%，FOMC 规则 | B4 之后 |
| spy_mon2 | SPY 周一→周三，0.30Δ，2%，TP 30%，FOMC 规则 | B4 之后 |
| iwm_fri3_w4 | IWM 周五→周三，0.20Δ，4%，ts 门槛 + FOMC | iwm_fri2 之后 |
| spy_fri2_w4 | SPY 周五→周二，0.20Δ，4%，ts 门槛 + FOMC | iwm_fri2 之后 |
| iwm_fri2_exitMon | 与 iwm_fri2 同入场（同门槛、含 FOMC 过滤），周一收盘用同一周二到期价差的真实周一报价平仓（`realize(exit_on=k==1)`，mid ∓ slip×半价差，费用照现行口径开平各一次）；替换 iwm_fri2 | 末位 |
| iwm_thu2_w4 | IWM 周四→周一，0.20Δ，4%，无 ts 门槛，FOMC 规则 | B4 之后 |
入场门槛 `final.ENTRY[backtest_spec(...)["entry"]]` + `strategy.fomc_ok`；选腿/成交沿用 `strat.build` + `books.Book`（现有 `exit_on` 已支持，无需新机制）。周一平仓要求四条腿周一都有真实行，缺则丢弃该笔（实际 0 笔缺）。

## 复现
```
cd IB2/sellput/explore/opt   # 环境变量 PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2
python b5_fillers/step1_build.py         # 建流缓存 + out/build.json
python b5_fillers/step2_baseline.py      # B4 复现
python b5_fillers/step3_standalone.py    # 单流统计 + 相关性 (out/standalone.json)
python b5_fillers/step4_eval.py          # 7 个候选 x 12 条件 (out/rows.csv, summary.csv)
python b5_fillers/step5_combo_detail.py  # 组合 + 非冻结权重敏感性 + 明细 (out/rows_combo.csv)
```

## 基线复现
readme/0.5：$25k 271.9% / −17.16%，$100k 273.2% / −16.78%，$1M 271.7% / −16.76%，与 README 完全一致；iwm_fri2 成交 52/45/45 次。

## 构建与数据缺口（slip 0.5 与 1.0 张数相同）
候选日 / 无腿 / 建成：iwm_fri2 168/56/112；iwm_fri3_w4 168/22/146；iwm_mon3_w4 157/49/108；iwm_thu2_w4 166/23/143；spy_mon1_w4 157/1/156；spy_mon2 157/4/153；spy_fri2_w4 168/18/150。无腿 = 没有目标到期日挂牌 / 间隔超过 normal_gap（节假日）/ 缺 delta 腿；开仓无报价、无路径 0 笔。过滤（VIX≤30、ts、FOMC、日历）后 slip 0.5 readme：iwm_fri2 105、spy_mon1_w4 151、iwm_mon3_w4 83、spy_mon2 123（patched 122）、iwm_fri3_w4 115（114）、spy_fri2_w4 143、iwm_thu2_w4 108。

## 单流（每单位风险，all / IS(≤2025-09-24) / REP；readme slip 0.5；n, mean, 亏损概率, 最差）
| 流 | all | IS | REP |
|---|---|---|---|
| iwm_fri2 | 105 +3.3% 7% −37% | 63 +3.2% 5% −37% | 42 +3.6% 10% −17% |
| spy_mon1_w4 | 151 +0.7% 12% −23% | 104 +0.7% 12% −23% | 47 +1.0% 11% −19% |
| iwm_mon3_w4 | 83 +1.8% 16% −51% | 48 +1.2% 17% −51% | 35 +2.6% 14% −29% |
| spy_mon2 | 123 +1.3% 17% −89% | 84 +1.5% 15% −89% | 39 +0.9% 21% −52% |
| iwm_fri3_w4 | 115 +3.9% 8% −31% | 81 +3.5% 9% −31% | 34 +5.1% 6% −14% |
| spy_fri2_w4 | 143 +2.4% 6% −30% | 101 +2.2% 6% −30% | 42 +2.9% 7% −9% |
| iwm_fri2_exitMon | 105 +2.1% 20% −17% | 63 +1.9% 19% −17% | 42 +2.3% 21% −10% |
| iwm_thu2_w4 | 108 +1.8% 10% −98% | 74 +1.7% 8% −98% | 34 +1.9% 15% −30% |
slip 1.0 各项低 0–0.2pp。日 P&L/风险相关（对现有流）：spy_mon1_w4 与 iwm_mon1(_w4) 0.50；iwm_mon3_w4 与 iwm_mon2 0.35；spy_mon2 与 iwm_mon2 0.57；iwm_fri3_w4 与 iwm_mon2 0.57、spy_fri5 0.48、iwm_fri2 0.47；spy_fri2_w4 与 spy_fri1_w 0.64、iwm_fri2 0.62；iwm_fri2_exitMon 与 iwm_fri1 0.77、iwm_fri2 0.67；iwm_thu2_w4 与 spy_thu6 0.51。

## 12 条件汇总（vs B4；Δ 单位 pp，ΔDD>0 = 更浅；n_dual = 年化更高且回撤更浅；nondom = 未被 B4 族 k∈{1.00..1.24} 支配的条件数）
| 候选 | n_dual | nondom | med ΔCAGR | min ΔCAGR | med ΔDD | min ΔDD | med ΔREP | 周五/周一上限内 |
|---|---|---|---|---|---|---|---|---|
| spy_mon1_w4 | 4 | 12 | +2.68 | +2.06 | −0.26 | −0.69 | +4.5 | 是 |
| iwm_mon3_w4 | 7 | 12 | +2.40 | +0.24 | +0.02 | −0.48 | −0.7 | 是 |
| spy_mon2 | 0 | 0 | −6.67 | −12.85 | −12.15 | −13.16 | −7.4 | 是 |
| iwm_fri3_w4 | 8 | 12 | +0.70 | +0.45 | +0.01 | −0.10 | −0.0 | 是 |
| spy_fri2_w4 | 7 | 11 | +1.23 | −0.12 | +0.00 | −0.16 | −0.0 | 是 |
| iwm_fri2_exitMon（替换 iwm_fri2） | 0 | 10 | −2.80 | −3.48 | +0.02 | −0.02 | −1.4 | 是 |
| iwm_thu2_w4 | 0 | 12* | −21.26 | −24.46 | +0.35 | +0.04 | −36.4 | 是 |
组合（事先指定 = 各类里"非被支配 12/12 且中位 ΔCAGR 最大"者：spy_mon1_w4 + iwm_fri3_w4）：
| 组合 | n_dual | nondom | med ΔCAGR | min ΔCAGR | med ΔDD | min ΔDD | med ΔREP |
|---|---|---|---|---|---|---|---|
| spy_mon1_w4 + iwm_fri3_w4（顺序：iwm_fri3 先于 spy_mon1） | 3 | 12 | +3.45 | +2.77 | −0.29 | −0.69 | +4.5 |
| iwm_mon3_w4 + iwm_fri3_w4（事后加测，非事先指定） | 8 | 12 | +3.30 | +0.76 | +0.01 | −0.48 | −0.4 |
| spy_mon1_w4 + iwm_mon3_w4（事后加测） | 3 | 12 | +3.06 | +1.85 | −0.26 | −0.69 | +4.6 |
非冻结敏感性（不参与裁决）：w=0.05 的 spy_mon1_w4 med ΔCAGR +2.63、min ΔDD −0.33、6/12 双优；iwm_mon3_w4 +2.07、−0.25、8/12。
* iwm_thu2_w4 的"非被支配"是平凡的：年化比 k≥1.00 的族成员都低。族网格只有 k≥1.00、步长 0.04，较粗。

## 结论逐项
1. 周一填充：机制与周五不同。周一上限（$25k 下）基本不绑，新流不是吃"余量"，而是按 w=0.10 实打实增加风险（全部占用 max_util、周一在场）。spy_mon1_w4 单流每单位风险只有 +0.7%，增益（+2.7pp）伴随回撤在 $100k/$1M 深 0.2–0.7pp；spy_mon2 灾难（回撤深 10–13pp，最差一笔 −89%，与 spy_thu6 / iwm_mon2 叠加）；iwm_mon3_w4 只有 +2.4pp、REP 略降。
2. 周五追加：iwm_fri3_w4 12/12 非被支配、回撤几乎不变（min −0.10pp），但年化只 +0.7pp（成交仅 9–19 笔）；spy_fri2_w4 成交 8–9 笔，+1.2pp，有 1 个条件（patched/1.0/$25k）被 B4 族支配。余量已被 iwm_fri2 吃掉，边际很小。
3. 提前平仓（周一收盘）：所有 12 条件年化 −1.3 到 −3.5pp，回撤基本不变（+0.66 到 −0.02pp），REP 降 0.6–2.4pp；亏损概率 7%→20%（2 天期权在周一 mid 变浅、而且开平各付一次费/滑点），释放的周一预算没有换回收益。否决。
4. 周四 IWM 周末跨越：无上限，周四以整档风险入场（108 笔），挤掉周五核心流（预算削单 214→346–420），年化 −18 到 −24pp、REP −33 到 −38pp；回撤更浅只是因为仓位被挤小。周四账本最差值（readme 0.5 $25k）：B4 −11.6%，加 thu2 后 −19.3%（各 12 条件 −19.1 到 −20.6% vs B4 −10.7 到 −13.3%），是原先的 1.6–1.9 倍。否决。
5. 尾部：周五 / 周一在场账本最差值全在 B4 上限内（cap_ok 全 True；周五 −86.1%（−12% 情景）、周一 −70.6%，均贴在上限，与 B4 相同）。上限是被削单守住的，周一新增的风险没有引发周一削单变多；但这不覆盖周一之外的日子（周二/三/四没有上限），周一流 iwm_mon3_w4 持有到周四。

## 裁决
事先规则：12/12 非被支配、median ΔCAGR ≥ +3pp、min ΔDD ≥ −1.0pp，取 median ΔCAGR 最大。
- 单个候选：无一通过（最高 spy_mon1_w4 +2.68pp、iwm_mon3_w4 +2.40pp，均 <3pp）。
- 事先指定的组合 spy_mon1_w4 + iwm_fri3_w4 形式上通过：12/12 非被支配、median +3.45pp（$25k readme 0.5 为 +5.67pp）、min ΔDD −0.69pp；但只有 3/12 严格双优，$100k / $1M 各 8 个条件回撤深 0.2–0.7pp，REP +4.5pp 主要来自 spy_mon1_w4，而 spy_mon1_w4 单流每单位风险仅 +0.7% 且相关性来自增加 Monday 杠杆而非"吃余量"。它的 +3.45pp 是把中位数刚好推过阈值（+1.4% 相对提升），未做任何独立复核；不建议据此改 B4，需父代理自行判断阈值是否算数。iwm_mon3+iwm_fri3（事后加测）+3.30pp、min ΔDD −0.49、8/12 双优，但 REP −0.4pp，同样属事后。
- 结论：周一 / 周五的"余量填充"推广只有 +2–3.5pp 的小幅增益，属于加杠杆而非发现新预算；提前平仓与周四流明确为负。未修改任何既有文件。
