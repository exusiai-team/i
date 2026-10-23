# Agent Note: Value 订阅期按清单逐年分批下载，每批同步到 HF 后可释放本地盘中文件

Status: implemented

## Problem

Value 订阅期要下的数据按上沿估算约 42 GB（zstd level 19）（[manifest.py](../../../../IB2/sellput/explore/theta_value/manifest.py) 的汇总），云端容器只有约 29 GB 可写磁盘，而且容器是临时的。
下载结果要同时满足两件事：本会话的研究线程能读到；用户能用 `uvx hf sync ./data hf://buckets/silverwolf-x/i` 拿到。下载会跨好几天，中断后要能接着跑，不能重下已经同步、已经从本地删掉的块。

## Decision

- **清单**：`sellput/explore/theta_value/manifest.parquet`，每行是"任务 × 自然年"一批，带优先级、`thetadl.py` 参数、该批全部月块路径、估算请求数 / 行数 / 字节。估算来自 `thetadl.estimate`，按每天合约数上沿，偏多。
- **执行**：`run.py` 按清单顺序对每批调用一次 `thetadl.main`，下载、续传、缓存判断全部沿用 `download/thetadl.py`，不另写下载代码。盘中任务从近往远排。
- **追加**：TODO 之外的标的排成新的优先级（P5：用户 2026-10-12 要求的 SOXX、SOXL），排在已完成的批次之后、不改旧批次名，重新生成清单后 run.py 只会跑新批次。
- **同步**：`--sync` 时每批下完，在后台线程里（与下一批下载重叠，同时最多一个）先列远端核对，已一致就跳过，否则在 IB2 目录执行 `uvx hf sync ./data hf://buckets/silverwolf-x/i`。`hf sync` 默认 `--no-delete`，不会因为本地已释放而删掉远端；排除 `*.tmp`、`*.parts/*` 和 `.thetadl.lock`（进程锁对下载者没有用，2026-10-12 曾被传上去）；随后 `hf buckets list -R --json` 逐个核对本批文件（含 `.nodata`、`.gaps.json`）的大小。
- **压缩**：文件按 zstd level 19 落盘（见[原始存储](../architecture/2026-09-30-thetadata-raw-storage-read-views.md)）；改用之前已下载的文件由同目录的 `recompress.py` 改写，下载进程停着时运行。
- **重试**：一批有失败块时等 10 秒、重新登录再跑；只要这一轮多下完了块就一直重试，连续 3 轮没有新块才算本批失败。2026-10-08、10-09 两次出现 `Invalid session ID`（同一账户在别处登录会让本会话失效），thetadl 随即停止队列，旧会话之后的请求全部失败，不重新登录整批都会白跑。
  起初是固定 3 次、间隔 120 秒，后来改成 20 次、间隔 60 秒。2026-10-11 03:20 UTC 起会话每次登录后 9–20 分钟就失效（单连线探测也一样，不是 runner 自己踢掉的）；一批 180 块的 at-time 要跑约 9 小时、重登二三十次，任何固定上限都会在批次中途用完，所以改按进展判断。重新登录后立刻可用，已下的日分片续用。
  同日 v16、v17 两小时的日志里，`Invalid session ID` 的逐请求退避（5、10、20、40 秒）占了两个槽约 27% 的时间，批次间隔又各 60 秒；有的隔 5 秒重试就好，真失效则等多久都没用。所以 thetadl 对会话失效改为每 3 秒重试、不退避，用完就让本批失败，由这里隔 10 秒重新登录。
- **释放**：`--free` 只在核对通过后删除本批的盘中文件（分钟报价）；EOD 与持仓量体积小，始终留在本地供研究读取。已同步、已释放的批次记在本目录的 `state.json`，重跑时跳过。

与 [IB2/TODO.md](https://github.com/silverwolfxai/i/blob/d2c6e57/IB2/TODO.md) 三的差别。用户 2026-10-08 要求 TODO 里要下的全部都要下，清单因此补回了 SOXL put-eod 和五个时点的 at-time；剩下的差别都只是多下，或者没有权限：

- 不下 `option-greeks1`：Value 没有权限（issue #4、#9 实测）。
- EOD、VIX EOD 从 2020-01 下到最近一个完整交易日，而不是只补 2023-05 以前：云端没有用户本机 2023-06 以后的旧文件，研究线程要连续样本。
- RUTW 尾盘报价下到最新，而不是只到 2024-06。
- at-time 从 P0 挪到最后（P4）：实测每个请求约 6 秒，5 个时点约 4 万次请求、两个槽约 40 小时。2026-10-09 比对 SPY 2026-01-02/05/06 的 15:30：dte10 内 7,244 个合约的 bid、ask、size、exchange、condition 与 1 分钟报价 15:30 那行逐值相同；at-time 多出的是服务端不按 max_dte 过滤的远月合约（一天 32–34 个到期日，报价只有 7–9 个）和每个合约最后一次报价变化的时间戳。
- RUTW "到期日当天取全天" 用 dte1 全天报价（2021-01 → 2024-06）代替：SDK 只在 `max_dte` 为真值时才把它放进请求，`max_dte=0` 等于不过滤；
  dte1 每天都包含当天到期的合约，代价是非到期日也下了次日到期的合约（估算约 0.4 GB）。

## Alternatives considered

- **全部留在本地，最后一次性同步**：步骤最少。否掉：估算总量超过容器磁盘，而且容器回收会丢掉还没同步的数据。
- **按月分批同步**：每批更小，丢失风险更低。否掉：一年 12 次 `hf sync` 与远端列表，开销大于收益；按年一批，单批最大约 2–3 GB。
- **核对用 `hf sync --dry-run` 的计划**：不用解析列表格式。否掉：dry-run 只说明本地与远端的差异判断，不证明文件已经完整上传；按大小逐个比对更直接。

## Consequences

- **收益**：下载与同步可以随时中断重跑；磁盘只需容纳一批盘中数据加全部 EOD；上传前后的核对有记录。
- **代价**：释放后的盘中数据只在 HF 上，研究线程要先 `uvx hf sync hf://buckets/silverwolf-x/i ./data`（或 `--include` 选子集）拉回来。`state.json` 只在本容器里；容器回收后重跑 `--sync --free`，`on_remote` 会对照 bucket 列表认出每个月块都已上传的盘中批次并跳过，只有含当月 `_partial` 的批次会重下。
- **前提**：bucket 是公开的。用户 2026-10-08 确认它只用来把数据传回自己电脑，下载完会删除 bucket，本专案期间不改私有，要求照常同步。

> 2026-10-23：批次写 `data/extra` 的 hive 分区，没有 `_partial`，见 [IB2 全部数据一个 hive 布局](../architecture/2026-10-20-ib2-data-hive-single-entry.md)。
