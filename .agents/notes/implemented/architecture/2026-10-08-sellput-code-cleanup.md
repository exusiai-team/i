# Agent Note: sellput 代码清理——只留 README 现行策略要用的代码，否决方向的研究脚本与输出移除

Status: implemented

## Problem

用户要求查阅所有脚本，清理无用脚本，依据 README 留下来的策略给代码瘦身。

清理前 `IB2/` 有 408 个 Python 文件、约 4.6 万行，其中 `sellput/explore/` 占 389 个；仓库跟踪的文件约 396MB。
大部分是试错表里已否决方向的研究脚本（`u2_*`、`f*`、`g*`、`s*`、`b2_*`–`b7_*`、`r2_*`）、合成定价（`synth/`）、多收益源（`multi_engine_research/`）和它们的输出。
现行档位真正要用的只是其中一小部分，但哪些是"引擎"、哪些是"一次性研究"从目录上看不出来：U 的日历来自一个 B2 门控研究的离线 API（`b2_gate_research/gate_lib.py`），到期处理与补位引擎写在研究脚本 `expiry_rule.py`、`r3_gapaware.py`、`gapfill.py` 里，利息脚本 `u3_cash.py` 借道试错表的重测库 `u2_i2_lib.py`。

## Decision

### 保留什么

以 README 的"结论速览""共同设定""策略"三节（二.1–二.5）为准，保留：

- 二.1 / 二.2：`margin.py`、`options.py`、`spread.py`、notebook、单测；`explore/spread/` 里 U 重跑与 U 上选参的脚本（`u2_oldk`、`u_expiry`、`u_expiry_bullets`、`u_combo`、`u2_final_grid`、`u2_cands`、`u2_filters_ladder`、`u2_neighborhood`、`u2_sizing`）。
- 二.3：`explore/weekend/` 本来就不进 git，没动。
- 二.4：`explore/soxl_timing/u2_select.py`、`u2_wrap.py` 与它们用的 `s02` / `s05` / `s09` / `s10`、`u2_patch.py`。
- 二.5：`opt/strategy.py`、`plan.py`、`tail.py` 及回测底层；`ab_xasset/` 的 U（`unified*`、`u_readme`、`u_chain`、`u_kcheck`、`u_select`）、跨标的验证（`panel`、`cells`、`analyze`、`transfer`）、`realperf`（按周重抽、尾部次数）、`entry_scan`（结论速览引用的开仓择时预筛）、`u3_cash`（结论速览的利息）。
- 数据基础设施 `theta_raw_refresh/`、`theta_benchmark/` 不属于策略，`IB2/AGENTS.md` 与 `test/` 引用它们，不动。

再从这些入口做静态依赖闭包（解析 import、`importlib`、`spec_from_file_location`，按 `sys.path.insert` 的目录消歧），闭包外的 `.py` 全部删除。
数据与输出文件：保留脚本按名字读的 `.parquet` / `.pkl`（面板、逐笔表、SOXL 面板），以及保留脚本自己的输出；其余删除。
另删掉跟踪进 git 的 `__pycache__/*.pyc`。仓库根的 `.gitignore` 是用户的规则（只跟踪 `.agents/`、`IB2/`，排除 `IB2/data/`），末尾加了 `__pycache__/`、`*.pyc`；改动先问用户。

### 结果

- `IB2/` 的 Python 文件 408 → 87、约 4.6 万行 → 1.26 万行；`sellput/explore/` 389 → 68。
- 共删 1,102 个文件（含输出与缓存），跟踪的文件约 396MB → 239MB。
- 整目录删掉：`synth/`、`multi_engine_research/`、`opt/` 下除 `r1_robust`（只剩 `lib.py`、`robust.py`）、`b2_gate_research`（只剩 `gate_lib.py`）以外的全部研究子目录；`opt/b7_research/` 只留 `out/intraday_manifest.json`（盘中盘口提案引用）。

### 保留文件里的瘦身

| 文件 | 改动 |
|---|---|
| `ab_xasset/r3_gapaware.py` | 去掉 R3 重配研究的变体、`main`，只留 U 引擎 `build`、`portfolio`；`portfolio` 加 `cash` 钩子（缺省 None 时与原逐位相同） |
| `ab_xasset/unified.py` | `run` 加 `cash` 参数，透传给 `portfolio` |
| `ab_xasset/u3_cash.py` | 改用 `unified.run`，不再依赖 `u2_i2_lib` / `u2_i2_bcommon`（及它们拉进来的 `b4_streams`、`b5_fillers`、`b5_sizing`、`b3` 与交易缓存）；去掉与 `ledger_worst` 的交叉断言 |
| `ab_xasset/expiry_rule.py` | 504 → 约 100 行：只留 U 用的到期成本（`min` / `anchor` / `minl`）与它要的盘口、结算价；并入原 `expiry.py` 的 `quotes`、`settle`、`strikes`。旧"整单平"、任其交割、盘后钉住与下午检查的研究移除 |
| `ab_xasset/gapfill.py` | 只留 `FILL_SLOTS`、`first_iwm` |
| `ab_xasset/realperf.py` | 只留 `boot`（`u_readme` 用）与 `tails`（结论速览的尾部次数）；边际衰减、旧口径路径、Deflated Sharpe 移除 |
| `ab_xasset/u2_rebuild_caches.py` | 去掉只给已删 `u2_i1_joint` 用的 `g14` 缓存重建 |
| `opt/b2_gate_research/gate_lib.py` | 463 → 约 140 行：只留 `Offline` 的离线防护、交易缓存读取、FOMC 补日与 B2 日历；门控回放与诊断移除 |

`weekend/`（本地、不进 git）的 `u2_common.py` 用到的 `R3.portfolio`、`GF.FILL_SLOTS`、`GF.first_iwm`、`ER.adjust`、`U.*` 都保留，签名不变。

### 文档

- README：代码表按清理后的文件重写；试错表表头加一句"表里的研究脚本已移除，用 `git checkout 4d7b11a -- IB2/sellput/explore` 取回"；代码一节末尾链接本笔记。
- `ab_xasset/README.md` 按剩下的脚本重写；`IB2/AGENTS.md` 的 explore 子目录列表去掉 `synth/`、`multi_engine_research/`。
- 其他笔记的 Verification 里提到的已删脚本不逐篇改：笔记是当时的记录，复现时按下面的方法取回。

### 取回已删脚本

清理前的最后一个提交是 `4d7b11a`（分支 `claude/improve-return-dd-d31hfa`）：

```
git checkout 4d7b11a -- IB2/sellput/explore            # 取回全部
git show 4d7b11a:IB2/sellput/explore/ab_xasset/u2_i4_b.py > u2_i4_b.py   # 只看一个
```

取回后的研究脚本依赖清理前的 `expiry_rule.py`、`r3_gapaware.py` 等完整版本，要整目录取回再跑。

## Alternatives considered

- **只删输出、不删脚本** —— 仓库会小，但"哪些是现行代码"仍然看不出来，用户要的是代码瘦身。否掉。
- **研究脚本挪到 `explore/archive/`** —— 不丢文件。否掉的原因：挪动后它们的 `sys.path` 相对路径全部失效，留着也跑不起来；git 历史已经完整保存，取回一条命令。
- **把 U 引擎重写成一个新模块（如 `engine.py`）** —— 名字更清楚。否掉的原因：本地的 `weekend/u2_common.py`（不进 git，改不到）按 `r3_gapaware`、`gapfill`、`expiry_rule` 的名字导入；改名会让 README 二.3 的 SOXL 信号周末脚本断掉。
- **连 `theta_benchmark/`（约 51MB 输出）一起删** —— 它是 ThetaData 下载的基准，`test/benchmark_thetadl.py` 按路径加载其中的 `baseline_thetadl.py`，笔记也链接它的原文快照，不属于策略代码。不动。

## Consequences

- 现行档位、README 的数字与实盘出单（`plan.py`）不变（见 Verification）。
- 试错表各行与旧笔记的复现命令要先取回清理前的脚本。
- 以后新增研究：结论进 README / 笔记后，否决方向的脚本不再留在 `explore/` 里；现行代码只在 README 代码表列出的位置。

## Verification

清理后在本容器重跑，输出与清理前提交的版本逐值比对（忽略行序与 1e-15 以下的浮点尾数）：

- `ab_xasset/`：`unified.py`、`unified_g.py`、`unified_nb.py`、`u_kcheck.py`、`u_readme.py`（全部 8 个 `out/u_readme_*.csv`）逐值相同；
  三个默认档 $25k slip 0.5：C80G 112.4% / −10.0%、B4G 214.8% / −18.1%、B4XG 268.1% / −20.8%，与 README 一致。
  `unified.csv` 另多出 B4XG 的 6 行（旧文件写于 B4XG 进 `strategy.TIERS` 之前），其余 78 行相同；没有提交这份重写。
- `u3_cash.py`（走 `unified.run` 的新路径）：`out/u3_cash.csv` 与 `logs/u3_cash.log` 逐字节相同；`realperf.py` 的 `out/realperf_tails.csv` 逐字节相同。
- `spread/u_expiry.py`、`u_combo.py`、`u_expiry_bullets.py`：逐值相同（zones 表只差行序）；`u2_cands.py`、`u2_sizing.py` 导入即运行，输出逐值相同。
- `weekend/u2_soxl.py`（本地）：`u2_soxl.csv` 逐字节相同。
- `opt/plan.py --tier {B4XG,B4G,C80G} --equity 25000 --replay 2026-09-18` 正常出单。
- 全部保留模块可导入；`ruff check --select F` 对改过的文件无报错。

运行注意（与清理无关的环境前提）：
- 本容器里 `Pool` 用 fork 会卡住，按项目约定用 spawn 跑（`multiprocessing.set_start_method("spawn")`，进程数 ≤ 4）。
- `u_readme.py` 的换标的一步要 `opt/_enriched/{QQQ,SPXW}_dte14.parquet`，用 `books.enriched` 现建（同 `ab_xasset/README.md` 的命令，标的换成 QQQ、SPXW）。
- `options.py` 依赖仓库外的 `IB/option_pricing.py`；本容器没有，`spread/u2_oldk.py` 没能跑，其余 SOXL 脚本用占位模块导入。
- `test_sellput.py`、`test_spread.py` 测的是没有改动的 `margin.py`、`options.py`、`spread.py`，本容器没有 pytest，没跑。
