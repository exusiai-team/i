# B2 持仓重叠门控研究（gate_half / unconditional_half）

对应笔记 `.agents/notes/rejected/feature/2026-09-28-b2-capital-granularity-and-tail-budget.md`
的「Next research priorities → 1. 先研究新增仓位的风险重叠」。只读现行库与既有缓存，不联网、不下载、
不改 strategy/plan/bt/g_lib/final/data/README/原始数据/共享缓存。**只报 agent 提出的结果，verifier_status 由父代理记录。**

## 三个配置（其余一律不变）

| case | 规则 |
|---|---|
| `baseline` | 现行 `strategy.TIERS["B2"]` 原样 |
| `gate_half` | 新单决策前先确认当日旧仓损益并剔除当天退出的仓；若任一**尚未退出**的 SPY 多日(h≥2)旧仓**累计浮亏 `total < 0`**（冻结口径，含开仓滑点与佣金），则当日新开 `iwm_mon2` 的风险预算 ×0.5，否则不变 |
| `unconditional_half` | `iwm_mon2` 风险预算无条件 ×0.5 |

`iwm_mon2` 只在周一开，所以门控实际只在周一改变决策；其他流、额度顺序（`TIERS["B2"]` 字典序）、
整数张、无利息、`max_util=1`、原佣金（`books.FEE` 已含在缓存 P&L 里）全部不动。

## 浮亏口径（这一条是本研究的判据核心）

每张存续仓按真实张数记三个数（见 `decisions.csv` 的 `spy_holdings`）：

- `market` = 当日中间价盯市 − 开仓中间价盯市（市值浮亏，排除开仓摩擦）
- `entry_cost` = 开仓摩擦 = 开仓滑点 + 佣金（= 开仓日 `pnl[0]` 的绝对值；`bt.realize` 下恒 ≥ 0）
- `total` = 累计浮亏含费用 = `market − entry_cost`

**触发判据用 `total < 0`**：冻结任务是「存续且浮亏的 SPY 多日旧仓」，按累计浮亏（含开仓摩擦）执行。
`market < 0` 只作**定义诊断**（`results.json → definition_audit / definition_comparison`、
`out/definition_diff.csv`），不是新候选、不进主矩阵。因为 `entry_cost ≥ 0 ⇒ market ≥ total`，
`{market 触发日}` ⊆ `{total 触发日}`；两口径的日期差与 `iwm_mon2` 下单差全部列在 `definition_diff.csv`。

笔记提醒「不能拿上一周五开仓费用造成的必然浮亏当周一信号，那会退化成几乎恒定的周一减仓」：
该提醒由 `anti_degeneracy_check` 披露而不是私改判据 —— 冻结口径下 688 日里有 153 个周一，
`gate_half` 减半的周一只有 **47** 个（`iwm_mon2` 实际开仓日 122 天），远不是恒定减仓；
口径差只多出 **2 个触发日**（`2023-07-07` 周五、`2025-07-14` 周一），其中只有 `2025-07-14`
有 `iwm_mon2` 新单，`total` 目标张数 = `market` 目标张数的一半（取整后成交），`market` 口径当天不减半。

## 口径与离线防护

- 固定 B2 日历 2023-06-01 → 2026-09-23（688 日，两种 slip 完全一致，见 `results.json → calendar`）：
  取**未补 2023-06-14** 的 B2 成交日期并集，与父代理验收参考 `b2_acceptance/reference_daily.parquet`
  的日期集完全一致（比补后的交易集多 2023-06-08/13/14 三个零损益日，故 685→688 只多零损益行）。
- baseline（`legacy`，slip 0.5）的逐日权益在 $25k/$100k/$1M 上与 `b2_acceptance/reference_daily.parquet`
  688/688 日完全一致（归一化权益 max|diff| = 0）。
- 历史 FOMC 的 `2023-06-14` 只在**进程内**补进 `strategy._FOMC`，基准与候选同时生效；`events.parquet` 未改。
- 定仓时点：`legacy` = 原 `bt.portfolio` 的上一日权益定仓；`current_equity` = 单列敏感性，
  先把当日旧仓损益计入权益再定仓（三配置同处理）。
- 只用当日及以前已知信息（`tr.pnl[:k]`），不读 `Trade.total`、未来 exit、未来 pnl；决策日在当天先确认
  已知旧仓损益、先剔除当天退出的仓（**同日退出不触发**），再定仓、再开新单，顺序 = 原 `bt.portfolio`。
- 离线：进程内禁 `socket.connect/connect_ex/create_connection`；`data.yf_daily` 在导入 signals/books/final
  前替换成只读已有 parquet（不判断 mtime）；`final.gen_trades` 替换成严格缓存读取，缓存缺失 `FileNotFoundError`
  fail closed，不重建、不下载。

## 文件与运行

```
b2_gate_research/
  gate_lib.py   离线环境 + 三条流回放 API（Offline / simulate / spy_holdings / trigger_total / trigger_market /
                definition_comparison）；GATE_BASIS="total" 是冻结主口径，market 只允许经定义诊断使用
  run.py        固定矩阵驱动，产出 out/results.json、out/results.csv、out/equity.csv、out/decisions.csv、out/definition_diff.csv
  test_gate.py  可运行自测（40 项，全部通过）；日志 out/test_gate.log
  out/          交付制品 + out/run.log（本次 run.py 完整 stdout）
```

```bash
cd <repo>
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
  .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_gate_research/run.py       # 完整固定矩阵
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
  .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_gate_research/test_gate.py # 自测
```

`run.py` 会先核对基准（`legacy`：25k .5 = 233.98%/−16.98%、100k .5 = 248.14%/−17.02%、
1M .5 = 252.73%/−17.10%、25k 1.0 = 218.71%/−16.74%，容差 0.05pp），再核对 market 定义诊断必须精确复现
判据修正前的 gate_half（`pre_fix_market_basis_checks`，12 组逐位一致），任一不符就退出、不产出比较结论。
两次连跑的 `results` 与 `definition_comparison` 逐位相同（确定性）。

### 自测清单（`out/test_gate.log`）

原 34 项检查编号全部保留并仍通过；判据修正使其中 2 项断言必须翻转（不是被删）：

- `4d`：原断言「只由开仓摩擦造成的浮亏不触发（market 判据）」→ 现断言「按冻结 `total` 判据触发、
  `market` 判据不触发」；
- `4e`：原断言「market 零不触发」→ 现断言「`total` 零不触发」。

新增 6 项：`0`（主矩阵口径 = total）、`4h`（合成摩擦日在真实回放里减半、`market` 口径不减半）、
`4i`（实际 `gate_half` 的 `halve` 与 `total` 判据逐日一致）、`9b`/`9d`（两定义的日期差与 `iwm_mon2`
下单差，含 2025-07-14 的减半关系与 26 个差异日）、`9c`（`market` 诊断精确复现判据修正前指标）。
合计 **40 项，全部 PASS / 0 FAIL**。

## 结果（legacy 定仓时点；`slip 0.5`）

| case | $25k 年化/回撤 | $100k | $1M | 全交易日 Sharpe(25k) | REP(25k) |
|---|---:|---:|---:|---:|---:|
| baseline | 233.98% / −16.98% | 248.14% / −17.02% | 252.73% / −17.10% | 3.955 | 305.43% / −10.03% |
| gate_half | 208.80% / −17.01% | 218.56% / −17.91% | 222.78% / −17.96% | 3.999 | 263.80% / −10.23% |
| unconditional_half | 205.59% / −17.08% | 217.72% / −17.94% | 221.73% / −17.96% | 4.290 | 254.75% / −10.32% |

`slip 1.0`（25k）：baseline 218.71% / −16.74%，gate_half 193.25% / −17.39%，
unconditional_half 192.98% / −17.31%。`current_equity` 敏感性、IS/REP/最差月/成交数见
`out/results.json`（36 行 = 3 case × 3 资金 × 2 slip × 2 定仓时点）。baseline 与 unconditional_half
在判据修正前后逐行完全相同。

- 触发与成交（$25k）：冻结口径 159 个触发日（其中周一 47 个），46 笔已减半成交（122 个 `iwm_mon2`
  开仓日全部成交）；`market` 定义下为 157 个触发日、45 笔。日历里 153 个周一，门控不是「近乎恒定的周一减仓」。
- gate_half 相对 baseline：三个资金规模、两种 slip 的年化都更低，回撤在 100k/1M 与 slip 1.0 上更差
  （25k/slip0.5 回撤近似：−17.01% vs −16.98%）；REP 年化也更低；唯一改善是全交易日 Sharpe（25k）与
  25k 的最差月（−8.05% vs −9.80%），不足以称为双优。无条件半仓结论更弱（收益更低、回撤更差，Sharpe 更高）。
- 结论（agent 提出）：这条门控没有给出可采纳的替代，不推出 B3、不改 B2 权重；按笔记口径属于负结果完成。

## 定义修正前后差异（冻结 `total` vs 诊断 `market`）

修正前实现用 `market < 0`（排除开仓摩擦）触发；冻结任务要求累计浮亏 `total < 0`。本表给出修正后的
主口径结果与 market 诊断列（后者 = 判据修正前的旧结果，逐位复现）：

| 条件（legacy, slip .5） | `total`（冻结，现行结果） | `market`（诊断 = 修正前） | Δ(cagr, dd) | `iwm_mon2` 下单差日 | 减半单 |
|---|---|---:|---|---:|---:|
| $25k | 208.80% / −17.01%，Sharpe 3.999 | 209.30% / −17.01%，Sharpe 3.983 | −0.50pp, 0.00pp | 26 | 46 vs 45 |
| $100k | 218.56% / −17.91%，Sharpe 3.978 | 219.20% / −17.91%，Sharpe 3.966 | −0.64pp, 0.00pp | 47 | 46 vs 45 |
| $1M | 222.78% / −17.96%，Sharpe 3.994 | 223.40% / −17.96%，Sharpe 3.981 | −0.61pp, 0.00pp | 47 | 46 vs 45 |

`slip 1.0` 同样：Δcagr 为 −0.48pp（25k）/ −0.54pp（100k）/ −0.57pp（1M），Δdd = 0；`current_equity`
敏感性为 −0.53pp ~ −0.80pp，Δdd = 0。12 组对照里 `market` 的 cagr/dd/触发日/减半单/目标张数都与
判据修正前的 `out/results.json` 逐位一致，baseline 与 unconditional_half 逐行不变 —— 修正只改触发定义。

- 日期差：`total` 比 `market` 多 2 个触发日 `2023-07-07`（周五，无 `iwm_mon2` 新单）与 `2025-07-14`
  （周一，有 `iwm_mon2` 新单）；没有 `market` 触发而 `total` 不触发的日期。
- `iwm_mon2` 下单差：`2025-07-14` 当天 $25k 目标/成交 34 张（`market` 68 张、baseline 77 张）、
  $100k 148 张（297 张）、$1M 1548 张（3097 张）；该日之后因整数取整沿权益路径外溢，$25k 共 26 个
  差异日、$100k/$1M 各 47 个，所有差异日 `total` 成交张数 ≤ `market`。
- 修正方向的影响：主口径（冻结 `total`）比修正前报告的口径最多再低 0.80pp 年化、最大回撤与修正前一致、
  全交易日 Sharpe 反而高 0.010~0.016，REP 年化有正有负。结论方向不变：gate_half 仍劣于 baseline。

## 限制

- EOD 只能验证机制：真实执行还需要下单时刻的盘口与存续仓位估值（由既有盘中盘口提案负责）。
- REP（2025-09-25 起）已被多轮研究查看，本轮不称新 OOS；三段都是历史分段，只用于否证与稳定性诊断。
- 触发/浮亏都建立在 ThetaData EOD（17:15 ET 生成报告时的 NBBO）之上，不是 15:45–15:55 可成交价；
  静态机制诊断不证明未来回撤更低。
- 判据修正后 `2025-07-14` 这类「只由开仓摩擦造成浮亏」的周一会进入触发集合（全样本只有这 1 天既有
  只由开仓摩擦造成的浮亏、又恰好有 `iwm_mon2` 新单），这是冻结口径的已知代价，已如实列入
  `definition_diff.csv`；若后续要排除开仓摩擦，需要用户先改冻结口径，本轮不自行替换。
