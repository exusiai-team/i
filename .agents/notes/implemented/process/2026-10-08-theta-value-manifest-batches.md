# Agent Note: Value 订阅期按清单逐年分批下载，每批同步到 HF 后可释放本地盘中文件

Status: implemented

## Problem

Value 订阅期要下的数据按上沿估算约 40 GB（zstd level 19）（[manifest.py](../../../../IB2/sellput/explore/theta_value/manifest.py) 的汇总），云端容器只有约 29 GB 可写磁盘，而且容器是临时的。
下载结果要同时满足两件事：本会话的研究线程能读到；用户能用 `uvx hf sync ./data hf://buckets/silverwolf-x/i` 拿到。下载会跨好几天，中断后要能接着跑，不能重下已经同步、已经从本地删掉的块。

## Decision

- **清单**：`sellput/explore/theta_value/manifest.parquet`，每行是"任务 × 自然年"一批，带优先级、`thetadl.py` 参数、该批全部月块路径、估算请求数 / 行数 / 字节。估算来自 `thetadl.estimate`，按每天合约数上沿，偏多。
- **执行**：`run.py` 按清单顺序对每批调用一次 `thetadl.main`，下载、续传、缓存判断全部沿用 `download/thetadl.py`，不另写下载代码。盘中任务从近往远排。
- **同步**：`--sync` 时每批下完在 IB2 目录执行 `uvx hf sync ./data hf://buckets/silverwolf-x/i`。`hf sync` 默认 `--no-delete`，不会因为本地已释放而删掉远端；随后 `hf buckets list -R --json` 逐个核对本批文件（含 `.nodata`、`.gaps.json`）的大小。
- **压缩**：文件按 zstd level 19 落盘（见[原始存储](../architecture/2026-09-30-thetadata-raw-storage-read-views.md)）；改用之前已下载的文件由同目录的 `recompress.py` 改写，下载进程停着时运行。
- **释放**：`--free` 只在核对通过后删除本批的盘中文件（分钟报价）；EOD 与持仓量体积小，始终留在本地供研究读取。已同步、已释放的批次记在本目录的 `state.json`，重跑时跳过。

与 [IB2/TODO.md](../../../../IB2/TODO.md) 三的差别，依据 2026-10-08 的首日实测（issue #4、#9）：

- 不下 `option-greeks1`：Value 没有权限。
- 不下 `option-at-time`：IWM、SPY 有全天 1 分钟报价；RUTW、SPXW、QQQ 改下 15:00–16:00 的 1 分钟报价，它覆盖 15:30–16:00 的所有时点。at-time 在 `expiration="*"` 时只能逐日请求，单独下并不省请求数。
- EOD 从 2020-01 下到最近一个完整交易日，而不是只补 2023-05 以前：云端没有用户本机 2023-06 以后的旧文件，研究线程要连续样本。
- SOXL 只下 call+put 的 option-eod dte45，put dte45 由读取层从超集筛出。
- RUTW 尾盘报价下到最新，而不是只到 2024-06；到期日当天取全天没有做，尾盘窗口已覆盖 15:50–15:55 的买回。

## Alternatives considered

- **全部留在本地，最后一次性同步**：步骤最少。否掉：估算总量超过容器磁盘，而且容器回收会丢掉还没同步的数据。
- **按月分批同步**：每批更小，丢失风险更低。否掉：一年 12 次 `hf sync` 与远端列表，开销大于收益；按年一批，单批最大约 2–3 GB。
- **核对用 `hf sync --dry-run` 的计划**：不用解析列表格式。否掉：dry-run 只说明本地与远端的差异判断，不证明文件已经完整上传；按大小逐个比对更直接。

## Consequences

- **收益**：下载与同步可以随时中断重跑；磁盘只需容纳一批盘中数据加全部 EOD；上传前后的核对有记录。
- **代价**：释放后的盘中数据只在 HF 上，研究线程要先 `uvx hf sync hf://buckets/silverwolf-x/i ./data`（或 `--include` 选子集）拉回来。`state.json` 只在本容器里，容器回收后要靠 HF 列表重建，未同步的批次会重下。
- **前提**：bucket 是公开的。用户 2026-10-08 确认它只用来把数据传回自己电脑，下载完会删除 bucket，本专案期间不改私有，要求照常同步。
