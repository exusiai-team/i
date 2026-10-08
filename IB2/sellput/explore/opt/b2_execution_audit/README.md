# B2 本地执行 / 数据口径审计（b2_execution_audit）

所有者：子代理（fixer）。父代理另有 `../b2_acceptance/`（`replay.py`、`verify_core.py`、统一基准），
本目录不复制它的职责，也不给 `verifier_status`。

## 1. 回答什么（冻结范围）

1. 本地到底有没有 **IWM / SPY 期权 15:45–15:55 的分钟级 NBBO**？
2. B2 每张票的 **目标合约**（开仓日的 short put / long put、同日到期或找腿日内）能不能在本地配上报价？
3. 报价 / 信号 / 开平仓 **记账时点**差在哪；报价字段（bid/ask/size/volume/close）能不能当"可成交价"用？

不回答：真实收益、盘中止损触发、GTC 成交、指派结算（本地无证据，一律降档，见 §5）。

## 2. 产物

| 文件 | 说明 |
|---|---|
| `audit.py` | 审计脚本。只读输入、离线护栏（`block_network` + `install_local_yf`）、只写 `--out` |
| `audit.json` | 机器可读结果，19 个 section（见 §4） |
| `test_audit.py` | 34 个离线自测（含"证据引文必须现场 grep 得到"的防伪测试） |
| `run_log.json` | 本次确实执行的命令、环境、退出码 |
| `README.md` | 本文件 |

## 3. 复现（就在仓库根跑，不需要联网）

```bash
# 出结果（覆盖写本目录 audit.json）
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
  ./.venv/Scripts/python.exe IB2/sellput/explore/opt/b2_execution_audit/audit.py

# 自测
PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
  ./.venv/Scripts/python.exe -m unittest discover \
  -s IB2/sellput/explore/opt/b2_execution_audit -p test_audit.py -v
```

- 研究日历：`2023-06-01 .. 2026-09-23`；FOMC `2023-06-14` **只在内存补齐**，不改 `events.parquet`。
- 离线：`block_network()` 让 socket 直连失败；`install_local_yf()` 把 `data/fetch.yf_daily` 等入口替换成本地缓存读取，
  缺缓存直接抛错（fail closed），不下载、不重建任何数据。
- `--max-scan N` 只影响工作区文件名扫描；一旦截断，结论降级为 `scan_truncated_not_conclusive`（见 §6）。

## 4. audit.json 的 section

`meta`（环境/argv/补丁清单/`repro` 命令）· `agent_proposed_status`（只有子代理自评）·
`inputs_data`（期权族清单/覆盖/列使用/events 指纹）· `clock_inventory`（时点字段可得性）·
`minute_quote_availability` · `clock_alignment` · `b2_trade_set` · `counts` · `fomc_readonly_check` ·
`plan_replay_demo` · `minute_proxy_guard` · `target_contract_pairing` · `reference_crosscheck` ·
`scope_verdicts` · `blockers` · `not_verifiable` · `future_data_contract`。

## 5. 三档边界（available 8 / unsupported 7 / not_testable 3）

- **available**：`eod_option_fields`、`same_day_eod_pairing`、`other_underlying_minute_quotes`、
  `leg_selection_tolerance`、`old_position_valuation`、`equity_used_for_sizing`、
  `fomc_2023_06_14_patch`、`six_condition_baseline`。
- **unsupported**（要付费档或自采才有可能）：`minute_nbbo_1545_1555`、`intraday_same_day_pairing`、
  `tradable_price_at_1550`、`report_generation_time`、`last_quote_time_timezone`、
  `stock_minute_bar_as_option_nbbo`、`signal_clock_vix`。
- **not_testable**（有 EOD 也判不了，需要成交流水/委托回报/指派记录）：`gtc_take_profit_fill`、
  `expiry_close_cost`、`assignment_settlement`。

关键计数（`audit.json` 实测）：

| 问题 | 结果 |
|---|---|
| EOD 报价字段 | `theta_callput_dte50` 80 个文件；列只有 `date/expiration/strike/right/bid/ask/close/volume/bid_size/ask_size`，**无时间戳列** |
| 目标合约同日 EOD 配对 | 982 张票 → 1964 条腿，找到 **1964 / 1964**、缺 0；双边（bid>0 且 ask>0）1529 条，`bid_size=0`（无买盘）435 条 |
| 目标合约 15:45–15:55 配对 | **0 / 1964** |
| 工作区带合约身份的分钟/tick 期权报价 | 19 个，全部是 **SPX**（`IB/sample_data/SPX/`，约 2.96 GB，2025-08-19 采集）；IWM/SPY **0 个** |
| 标的分钟 K 线（OHLCV，无合约身份） | 16 个（QQQ / SOXL / CN tick 等），**不能冒充期权 NBBO** |
| `IB2/data` 全量 schema 扫描 | 999 个 parquet/csv；带时间戳列 3 个（SOXL 1h/1m、yf earnings），带 `strike/right/expiration` 的 **0 个** |
| 最后报价时点 / 报告生成时点 | **未存**：入库时 `created` 被 `.dt.date()` 截断（`data.py:45`、`thetadl.py:126`） |

**17:15 ≠ 15:50**：ThetaData 的 EOD 报价是收盘后（文档说约 17:15 ET）生成的一次报告，它是**报告生成时点**，
不是 15:45–15:55 的成交时点；本地连这个时点都没保留。因此不能用 `date` 或 17:15 冒充 15:50 的可成交价，
也不能把股票分钟 K 线当期权 NBBO。

## 6. 防替代 / 防伪机制（可被父代理独立复核）

- `has_option_schema()`：CSV 也看表头（旧版只看 parquet 列名，会漏掉本地 SPX 分钟报价）。
- `classify_timestamped_file()`：要"合约身份（strike + right/expiration）+ 双边报价"才算期权盘口；
  只有 OHLCV 的是标的 K 线，归 `underlying_bars`。
- `--max-scan` 截断 → `verdict_iwm_spy = scan_truncated_not_conclusive`，`minute_nbbo_1545_1555` 降为 `not_testable`。
- `blockers()` 的证据一律由 `code_ref()` 现场 `grep` 定位；定位不到就现形（自测 `TestEvidenceIntegrity.test_blocker_code_refs_resolve`），
  不再写死行号或转述。
- 父代理基准只在内存复现：`b2_trades_for(slip, patch_fomc)` 只过滤 FOMC 命中笔，不写 `strategy._FOMC`，不写 `events.parquet`。

## 7. 两套基准：必须标清，不可混比

| 基准 | id | 日历 | 交易集 | 对齐谁 |
|---|---|---|---|---|
| 原日历基准 | `own_calendar_no_fomc_patch` | **不补** 2023-06-14 | 982 笔 | 笔记 `2026-09-28-b2-capital-granularity-and-tail-budget.md`：cagr 2.3617 / maxdd -0.1681 / sharpe(交易日 ffill) 3.973 / worst_m -0.0985 |
| 统一基准 | `unified_baseline_calendar_patch_2023_06_14` | 内存补 2023-06-14 | 979 笔 | 父代理 `../b2_acceptance/reference_results.json`：3 资金 × 2 slip 全匹配（max abs diff 3.55e-15） |

两套日历样本数不同（982 vs 979），**禁止跨基准相减或互相顶替**：统一基准的数字只能与 `reference_results.json` 比，
原日历数字只能与笔记比。`audit.json` 里两套并列：`reference_crosscheck.basis` 给定义，
`reference_crosscheck.conditions[].own_calendar_baseline` 给原日历数字，统一基准数字在 `conditions[].{cagr,dd,sharpe,worst_m,sharpe_full}`。
另注：`g_lib.report` 的 `sharpe` 与"交易日 ffill"口径的 `sharpe_full` 是两个数（如 $25k 原日历 4.396 vs 3.973），
笔记的 3.973 是后者，不能互换。

## 8. 已知限制

- 本地只有 EOD 期权数据 ⇒ 所有盘中问题（15:50 可成交价、漏成交、GTC 触发日、到期日平仓成本）只能标 unsupported / not_testable。
- EOD 层 435/1964 条腿当天 `bid=0`（`bid_size` 也为 0），mid 只能由 ask 单边代理；2 条腿出现 `ask <= bid`。
- 工作区 SPX 分钟报价与本轮目标合约（IWM/SPY）不可配对，也不允许当代理变量。
- `--max-scan 400` 默认值覆盖不到的工作区角落由 `scan.truncated` 显式声明，不静默当作"没有"。
- 本审计不改任何生产代码、原始数据、共享缓存与研究笔记；`audit.py` 的可写路径只有 `--out`。
