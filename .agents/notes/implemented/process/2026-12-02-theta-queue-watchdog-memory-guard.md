# Agent Note: theta-queue 全自动续跑：开头排队 + workflow_run 看门狗 + 下载机看门狗 + 进程内内存 / 卡住保护

Status: implemented

## Problem

2026-12-02 run 46689643733 跑到 5h10m 时，GitHub 报「hosted runner lost communication with the server」。job 停在下载步骤，
收尾那步（派下一轮）没跑，链就断了。cron `17,47` 理论上兜底，实际 theta-queue 一次 schedule 都没触发过（theta-recompress 的 cron
也从 12-01 09:03 起停了），队列空停近 9 小时，直到用户发现。runner 失联后日志拿不到。状态评论最后一次更新比失联早 45 分钟，
当时在下 B3-5 的 NDXP（1 分钟报价 dte45，单月 5–7.5 千万行），在途 6 块。

用户要求：全自动，并且不能拖慢下载。

## Decision

四层，各管一种失败：

1. **每轮开头派下一轮**（theta-queue.yml，见 [云端队列](2026-12-01-theta-cloud-queue-actions.md)「接力与单会话」）：
   下一轮排在 concurrency 组里等着，本轮怎么结束都能接上。
2. **workflow_run 看门狗**（main 上的 `theta-queue-watch.yml` → `theta_standard/watch.py`）：每轮 theta-queue 结束都触发一次，
   没有在跑也没有排着的、workflow 又没停用，就派一轮。兜的是第 1 层的派单本身失败（API 出错、排着的那轮被取消）。
3. **下载机看门狗**（计划任务 ThetaWatch，每 15 分钟跑 `watch_task.cmd` → `watch.py --stale`）：除第 2 层的判断外，
   某轮开跑超过 25 分钟、状态评论 20 分钟没更新，就取消它，让排着的那轮接上。这是 GitHub 之外唯一常开的观察点，
   兜 runner 半死不活（不失联也不干活）和 GitHub 事件不触发两种情况。它只调 GitHub API，不连 ThetaData，不占会话。
4. **进程内保护**（cloud.py `guard` 线程，每 5 秒）：可用内存低于 2 GB（子进程起来 60 秒以后才判），或 thetadl 子进程 900 秒
   没有一行输出，就 terminate 它，走原有的「返回码非 0 → 重新登录再跑」。日分片和月文件都是原子写，只丢在途的那几天。
   状态行加「内存可用 x/y GB」和重启次数，下次出事有读数可查。
   **2026-12-02 上线当天修正**：第一版只看可用内存，run 46825687364 在 NDXP 2022（单月 9 千万行）上 28 分钟连杀 9 次，
   每次一过 60 秒宽限可用内存又跌回 2 GB 以下（最低 0.8 GB）。当时推断大户不在下载子进程，改为读 /proc 按进程合计 RSS
   （下载子进程连子孙算一户，另认 cloud、hf），只有下载子进程是最大户才重启，否则每 5 分钟最多告警一条；诊断行常显
   「内存大户」前三。**这个推断是错的**：按进程合计后的读数是 thetadl 13–15 GB，重启后一分钟内就涨回去。根因与修法见
   [逐日内存闸](../bug-fix/2026-12-02-thetadl-memgate-ndxp.md)；guard 留作兜底。

决策逻辑写成纯函数 `watch.decide`，第 2、3 层共用。幽灵 run 46580995502（GitHub 拒绝取消 / 删除）不算排着。

### 为什么内存护栏用「重启子进程」，不改下载参数

本机实测（NDXP 2021-07 月文件，7,527 万行，按 21 个交易日还原成 zstd 1 日分片）：

| 场景 | 峰值内存 | 用时 |
|---|---|---|
| 单日 DataFrame（polars `estimated_size`） | 0.18–0.26 GB | — |
| 月文件流式写（`sink_parquet` zstd 3），polars 16 线程，单个 | 3.4–3.6 GB | 2 s |
| 同上，`POLARS_MAX_THREADS=4`（同 runner），1 个 / 同进程 4 个并发 | 0.65 / 2.0 GB | 3 / 12 s |
| 小行组（262144）4 个并发 | 2.2 GB | 12 s |
| pyarrow 逐日写 4 个并发 | 3.2 GB | 27 s |

在 4 核 runner 上，写盘和在途日数据加起来大约 4–5 GB，离 16 GB 很远，单看这一项解释不了饿死。剩下的可能（SDK 在途缓冲、
跑久了的内存碎片、xet 上传缓冲）从历史数据里分不出来。改任何下载参数（少开写盘线程、少开执行者）都是在赌元凶，
还会拖慢正常时的速度。重启子进程不管元凶是谁都管用，正常时零开销，触发一次只花十几秒加在途的几天。

## Alternatives considered

- **只靠 cron 兜底**：最简单，GitHub 原生支持。否掉：这个仓库的 schedule 实测一天没触发过一次，GitHub 也不保证准时。
- **限制 NDXP 这类大块的并发（写盘线程 4 → 1，或执行者减半）**：直接压低峰值。没采用：实测写盘不是大头（同 runner
  4 并发才 2 GB）；减执行者会让槽空转，正常时就变慢。等状态行里有了内存读数、确认是哪一项再针对性改。
- **`MALLOC_ARENA_MAX=2` 压 glibc 碎片**：多线程 Python 长跑时 RSS 上涨的常见解法。暂不采用：没测过对 thetadatadx
  解码吞吐的影响，内存护栏已经兜住了；读数表明是碎片时再试。
- **pyarrow 逐日写月文件**：一次只装一天。否掉：实测比 polars 流式慢 8–10 倍，峰值内存反而更高。
- **看门狗也放在 Actions 里用 cron 轮询**：不需要别的机器。否掉：依赖的正是不触发的 cron。

## Consequences

- 收益：链断（runner 失联、派单失败、事件不触发）和卡死（状态评论不动）都能自动恢复，正常时下载速度不变。
- 代价：
  - `gh run cancel` 只停当前轮，排着的会接上，看门狗也会续派；要停整条队列用 `gh workflow disable theta-queue.yml`
    （两个看门狗见停用就不动）；
  - 下载机上要放一个能派 workflow 的 GitHub 令牌（`C:\Users\Administrator\.config\theta_watch_token`）；
  - 内存元凶仍未确定，护栏只能止损：如果每轮反复触发，状态行的重启次数会显示出来，那时再改参数。
- 测试：`IB2/test/test_theta_cloud.py` 的 `test_guard_restarts_on_low_memory_or_stall`（内存低、宽限期内、卡住、正常、
  暂停中五种）；`IB2/test/test_theta_watch.py` 的 `test_decide`（停用、链断、正常、卡死有排队、卡死没排队、刚开跑、
  不带 --stale）。`watch.py --stale --dry-run` 已在本机读过真 API。
