# Agent Note: thetadl 写盘多线程、盘中块网络不等压缩，在途请求上限交给 thetadatadx

Status: implemented

## Problem

2026-11-30 在 GitHub Actions 上测同一批 24 块（QQQ、SPY dte45 2016 全年，与 B0-5 同参数）：2 核 runner 墙钟 699 s，
其中写盘 657 s，SDK 请求累计 1492 s；同批在 4 核 instabox 上 394 s。网络和服务端两边一样快，慢在本地：
月文件写成 zstd 19（用户 2026-10-08 指定）是 CPU 活，而写盘池只有 1 个线程；盘中块拿到结果后要一直占着
"在途结果"名额（`inflight`）直到月文件压完，写盘一慢网络线程就停下来等。

另外 thetadl 在 thetadatadx 外面又套了一层同样大小的进程内信号量 `request_slot`，日志里的"等待"统计的是
8 个执行者排队抢 4 个槽的时间，看着像流程卡住；thetadatadx 本身已经按账户档位限在途数（Standard 4）。

## Decision

- **写盘多线程**：`Downloader.run(jobs, workers, writers)` 的写盘池有 `writers` 个线程，默认 = 槽数、不超过 `workers`；
  命令行 `--writers`。每个块的输出、`.tmp`、`.gaps.json`、分片目录都是自己的，`_measure` 有锁，删共用父目录已吞 `OSError`。
- **盘中块网络不等压缩**：盘中端点（`DAILY`）的结果是盘上 zstd 1 日分片的惰性拼接（`LazyFrame`），不占内存——
  拿到就放开 `inflight`，压成 zstd 19 月文件交给写盘池排队。积压上限 `writers × BACKLOG`（`BACKLOG = 8`）块，
  只在压缩长期跟不上时让网络等，防分片把盘撑满。EOD / OI 这类整块在内存里的结果照旧受 `inflight` 限制。
- **在途请求上限交给 thetadatadx**：删掉 `request_slot`、`_SEMAPHORES` 和 `wait_seconds`；thetaref 同样直接调用。
  thetadatadx 的请求信号量 = 连接池大小 = `max_concurrent_requests`（tdxclient 设成槽数；不设时它按登录返回的档位自取），
  超额由它收 `ResourceExhausted` 退避重试。执行者数仍是 `槽数 × OVERSUB`，保证它的队列里一直有活。
  "SDK 请求"计时从此含在 thetadatadx 内排队等槽的时间。

## 实测（GitHub Actions，同一批 24 块）

| 配置 | 墙钟 | SDK 请求累计 | 写盘累计 |
|---|---|---|---|
| 2 核，写盘 1 线程 | 699 s | 1492 s | 657 s |
| 4 核，写盘 4 线程 | 394 s | 1317 s | 1011 s（4 线程叠加） |
| instabox 4 核，写盘 1 线程（对照） | 394 s | 1504 s | 325 s |

4 核 + 4 写盘线程时墙钟回到网络上限：4 个槽的利用率约 83%（1317 / (4 × 394)）。

## Alternatives considered

- **把月文件压缩降到 zstd 3**：写盘约快一个数量级，2 核也够。否掉：zstd 19 是用户定的存储格式（小约 13%），
  多线程已把写盘移出关键路径，不必动格式。
- **OVERSUB 降到 1，去掉排队**：日志里不再有"等待"。否掉：执行者在槽外做拼接、写分片时槽会空着，利用率下降；
  外层信号量去掉后排队只发生在 thetadatadx 内部，不再单独统计。
- **改用 thetadatadx 的分片批量拉取（`shard_concurrency` / `.stream(handler)`）替换自己的逐日拆分**：可能更快、内存更省。
  暂不做：逐日分片是续传检查点，换掉要重做续传与 `.gaps.json`，需要单独测。

## Consequences

- 收益：2 核以上机器写盘不再拖住网络；统计里没有了误导的"等待"；少一层并发控制。
- 代价：盘中块积压时盘上同时有 zstd 1 分片和压缩中的月文件，峰值占盘比以前大（上限 `writers × 8` 块）；
  在途上限的保证从 thetadl 移到第三方库，单测（`Fake` 客户端没有这层）只能测执行者数上限。
- `IB2/sellput/explore/redis_dl/bench.py` 这类旧基准还引用 `T.request_slot`，已不能直接运行。
- 测试：`test_writers_compress_in_parallel_up_to_limit`、`test_network_does_not_wait_for_compression`、
  `test_in_flight_requests_bounded_by_executors`。
