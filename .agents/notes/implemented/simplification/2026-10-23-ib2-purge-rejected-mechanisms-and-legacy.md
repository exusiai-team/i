# Agent Note: IB2 删已否方向的机制与变体、框架与下载层的历史残留

Status: implemented

## Problem

IB2 经过 #41、#97、#107、#113、#114 多轮探索与重构，核心代码和指引文档里积了三类残留：

- **已否方向的机制还挂在框架上**：`scripts/plugin/weekday.py` 的 `Tier` 有 9 个字段只服务于已判"不算进步"的方向（迷你指数、权利金厚度门槛、跨日预算预留、到期日盘中停损、按最大亏损停损、限价挂到 15:00、周一上午开仓、日历精细化、分段让价），外加周五→周三的 `iwm_fri3`。框架为它们保留了 stop 条件单、`Need.eod_minute`、`"^RUT/10"` 日线换算。每次改 weekday 都要绕开这些分支，单测也要一起维护。
- **死代码与兼容别名**：`pipeline.py` 按修改时间判断过期，与"按内容指纹判断失效"相矛盾，而且没人调用；`Market.from_frames`、`_minute_snapshots`、`chain_forward` / `select_spread` / `expiry_cols`、`metrics.curve` 只剩单测在调；`results.csv` 的 `engine` 列恒为 `scripts`，是新旧两套框架并存时留下的；`EXERCISE_FEE` 恒为 0；`evaluate --issue` 默认指向 #41。
- **下载层与文档说的是已删的东西**：`thetadl` 还保留旧版 PID 锁检查（#112）、本地推导的空壳（`derive()`、`--no-derive`）、stock-eod / index-eod 端点和按年切块；而日线已统一只用 hive `yf_daily`，本机也没有这两类数据。AGENTS.md 还写着 `SPLITS` 在 `market.py`、"股票 EOD 用 `--chunk year`"、s26_spec 旧链对照；sellput/README 仍把旧链 `s26_spec.py` 当成榜单来源，把旧 `plan.py` 当成出单工具。

后来的 Agent 读到这些，会把已否方向当成现行能力去组合，或照文档调用已经不存在的参数。

## Decision

做一次破坏性清理，不留兼容层（用户 2026-10-23 定范围："删已否机制及其变体"）。

**删除边界：只删"专为已否方向存在"的东西。**

- 删 `Tier.index / thin / reserve / xstop / stop_basis / entry_till / at / cal / entry_steps` 与 `iwm_fri3_d25_w2`，以及只用它们的 29 个变体（VS15IX* / PT* / RF* / XE* / W50 / W33 / W100 / AM* / F2AM / M5T15 / VS1M5T15 / M5W50 / W75，IWMWC / IWMWS / IWMWS3）。RESULT.md 已否方向里对应的 10 行标 †，要重开从 git `8ae5518` 取回。
- 机制只要还有一个现存档在用，就保留，连同用它的已否变体：`cap_vol`（VSC15 / VC2）、`stop_mid`、`entry_confirm`（`Order.confirm`，同时是 #97 容量检验的成交模型敏感性工具）、`entry` 的 chase、`alt`（IWMWG60 的替身流分析）、`hold`、`adapt`、`rv_gate`、RUTW 补位、`ts`。
- 框架随之删 stop 条件单（`Order.trigger`、`fill_stop_path`、`bt.close` 的 `order_kind / limit / good_till`）、`Need.eod_minute` 与 `_eod_from_minute`、`_SETTLE` 的 MRUT / XSP。保留 `fill.mid_net`，因为 explore 的拆解脚本还在用。
- 死代码与别名：删 `pipeline.py`、`from_frames`（单测改用 `Market(..., raw=False)`）、`_minute_snapshots`（单测里留一个三步的辅助函数）、`_quote_files`、`chain_forward / expiry_cols / select_spread`、`metrics.curve`、`EXERCISE_FEE`、`results.csv` 的 `engine` 列与补列迁移分支、`margin.CACHE` 等转引。`STRESS_DROPS` 只留实际报的 `(0.03, 0.12)`。
- 行为收紧：`evaluate --register` 必须给 `--issue`；bitcheck 示例改用 `--base HEAD --only <代表档>`，不再联接已删的 `scripts/_cache/minute_path`。
- 下载层：`SingleSession` 只剩操作系统文件锁；删本地推导残留、stock-eod / index-eod 端点、`UNDERLYING`、`MAX_DAYS`、非整月切块；`hive.LAYOUT` 去掉 `stock_eod / index_eod` 与无人用的 `flat` 深度；保留 `_is_raw`，它也负责识别损坏文件。
- `market.SPLITS` 保留：它是数据层给策略的再导出，策略不直接 import 下载模块。文档改为写明定义在 `download/yfdata.py`。
- 文档只写现行：PERFORMANCE 第三轮压成一句，指向取代它的第七轮；删 `_raw_minutes`、`_partial` 水位与过时的 23 档基线；已删的核对脚本注明 git `6ea097b`。
- explore 里只为已删机制写的脚本一并删除（r26 floor / bitcheck、r27、r28、r29、r31 delta_split / full_delta、i97 steps / cal_p2p3、index_sub）。

## Alternatives considered

- **只清死代码和文档，变体与 `Tier` 机制全部保留**：最安全，旧变体随时能 `evaluate` 重跑。否掉的原因：已否机制本身就是 weekday 里最大的复杂度来源，留着清理就没做到要害；RESULT.md 的结论和 git 历史已经足够重开。
- **只留 RESULT.md 总览上的 5 档，其余变体全删**：最彻底。否掉的原因：V / L / I / R / E 系、SOXL、IWMW 跨标的系不依赖已否机制，删了只减少文件数，不减少框架复杂度，还会让 trials.csv 里的大量登记无法复现。
- **连 `entry_confirm` / `Order.confirm` 一起删**（它的两个变体 VS15M5P1 / H2 已否）：否掉的原因：RESULT.md 的容量结论（"穿过 1 个价位才成交时挂牌起约 135%"）来自它对 IWMW 的检验，`i97/capacity.py` 还在用。
- **删 `market.SPLITS` 别名，让策略直接 import `yfdata`**：否掉的原因：会让策略文件依赖 `download/` 的 `sys.path` 设置，打破"策略只经 engine 取数"的分层。

## Consequences

- 收益：`weekday.py` 1003 → 741 行；`Tier` 少 9 个字段，`times()` / `needs()` / `_open()` 不再有 cal、xstop、steps 分支。下载层少一类端点和一整套锁兼容逻辑。注册变体 120 → 92。文档与代码一致，不再把旧链当现行。
- 代价：29 个变体不能再直接 `evaluate`；trials.csv 里它们的登记仍然有效，但复现要先从 git `8ae5518` 取回代码。以 HEAD 之前的提交为 base 的 bitcheck 不再联接 `minute_path` 缓存，旧树会自己重建。外部脚本如果还调用 stock-eod、`bt.close(order_kind="stop")`、`Market.from_frames`、`margin.CACHE`，会直接报错，这是有意的。
- 第二轮又删了三处：soxl 的 polars 包装 `iv_atm` / `select_legs`（单测改测 `_cols` 版本）；`market.asof_snapshot` 的 eager 包装（调用方改用 `asof_snapshot_lazy(...).collect()`）；`robust.walk_forward` 连同 `spec.FOLDS` 和 AGENTS 五.2 的"向前滚动"亮点。没有策略实现 `select`，gate 每次都只输出"不适用"，所以这条亮点从来没有生效过（用户 2026-10-24）。
- bitcheck 多进程同时写 `scripts/_cache` 时，Windows 会报 `PermissionError`。现在的处理：缓存发布用 tmp + `os.replace` 并带重试；只要有一次运行出错，就不写摘要缓存，避免把错误当成结果记下来。

## Testing

- 清理当时：`python -m unittest discover -s IB2/scripts/tests -t IB2` 169 个通过；随后精简单测（删同义反复的配置断言、已删功能的守卫、计时基准、重复分支），现为 112 个。
- `python -m unittest discover -s test`（在 `IB2/` 下）：清理当时 110 个通过，精简后 83 个。`test_thetadl` 改成 TestCase 后，原先 discover 跑不到的 5 个测试也会运行；quarter split 固定 `OVERSUB=1`，去掉了竞态。
- sellput 单测：32 个通过，精简后 26 个。`ruff --select F,E9` 无告警。
- `python -m scripts bitcheck --base HEAD --only IWMWG60 IWMW VS15 VS15M5 VS15M5MID VS15M5P1 VS15M5XRS3IM1W2 VS15M5XRS3IM1W2FB SOXLF QQQW SOXXWF VSC15 PlanC`：13 档 × 3 段，117 张表相同。代表档覆盖了限价、中间价停损、成交确认、替身流、只做 IWM、跨标的 hold、平静放宽上限、不查期限结构等仍保留的路径。
  - 第一轮有 2 档报差异：base 树的缓存摘要记下的是多进程同时写 `scripts/_cache` 时的 `PermissionError`，不是表的摘要。删掉那份缓存重跑后相同，单进程（`--workers 1`）复跑也相同。

## Related

- 同批删除 10 篇过时笔记（被取代的中间档位与流程、已落地或已过时的提案、不再成立的一次性记录），入站链接改指向取代它们的笔记；归档篇按封印规则保留。

- [IB2 数据单一 hive 入口](../architecture/2026-10-20-ib2-data-hive-single-entry.md)：stock_eod / index_eod 与 flat 深度由本篇删除。
- [FREE 单请求流水线](../process/2026-09-29-thetadata-free-serial-pipeline.md)：PID 锁检查与 stock-eod 端点由本篇删除。
- [stock-eod 按年切块](../process/2026-09-30-thetadata-rpm0-stock-year-chunk.md)：端点已删，按年切块不再适用。
- [sellput 代码清理](../architecture/2026-10-08-sellput-code-cleanup.md)：同一类"只留现行代码、已删脚本从 git 取回"的清理。
