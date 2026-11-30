# Agent Note: ThetaData 盘中逐日下载改成单进程线程池，去掉子进程、SharedSession、跨进程槽锁和 --rpm

Status: implemented

## Problem

2026-10-31 用户想用本地 Redis 给下载提速，并要求"去掉不必要的组件，可以破坏兼容"。先用 pyinstrument 剖析 QQQ 1 分钟 NBBO dte10 一周（551 万行，逐日串行）：

- 180 s 里 161 s 在等 gRPC 数据流，解码 16 s（其中约 10 s 是 numba 缓存没命中时的编译），写日分片约 1 s，拼月文件加 zstd19 1.6 s。
- Redis 能替代的只有写日分片和读回这一段，不到 2%，所以不接 Redis。

剩下的是流程本身的开销。原来盘中逐日端点交给 `slots × OVERSUB` 个 spawn 子进程（[盘中子命令](../feature/2026-10-08-thetadata-intraday-endpoints.md)）：

- 每个子进程要重新导入 polars、thetadl，numba 编译缓存没命中时各编译一次。
- 每个子进程用 `SharedSession` 新建一个 client，各开一条冷 TLS 连接。
- 请求槽是 N 个跨进程文件锁（[按订阅档决定请求槽数](../process/2026-10-08-thetadata-tier-n-slots.md)），抢不到时每 50 ms 轮询一次。

子进程当初是为了绕开 SDK 的 Python 解码占 GIL；[解码换成 numba nogil](../process/2026-10-11-thetadata-fast-decode-network-first.md) 之后，这个理由已经不成立。

## Decision

- `Downloader` 只用线程。盘中逐日端点由 `Downloader._days`（`ThreadPoolExecutor`，`slots × OVERSUB` 个线程）按天领取，月块的日子在 `run()` 期间分给全部线程。全部线程共用 `make_client()` 建的一个 client，也就是一条 HTTP/2 连接。
- 在途请求数由 thetadatadx 自己的请求信号量封顶（`Config.max_concurrent_requests` = 槽数）；thetadl 不再另设 `request_slot`，见 [写盘解耦与去掉外层请求槽](2026-12-01-thetadl-write-decoupled-sdk-slots.md)。
- 跨进程只靠 `SingleSession`（`data/extra/.thetadl.lock`）保证本机只有一个下载进程；`thetaref` 也在 `SingleSession` 里跑。
- 删除：`_fetch_days_in_child`、`SharedSession`、`client_factory` 参数、`RateLimiter`、`REQUEST_LOCK` 与 `%TEMP%/thetadata-request.<i>.lock`、`--rpm` / `DEFAULT_RPM`。官方并发页只限在途请求数，不限每分钟次数。
- `_daily` 里一天失败后，还没开始的日子直接放弃，只等在途的收尾。这保持了串行时"失败后不再请求后面的日子"的行为，会话失效时不白发请求。

## Alternatives considered

- **本地 Redis（或进程内 fakeredis）存日分片或响应缓存**：内存读写比磁盘快，还能跨进程共享。否掉：剖析显示可替代的部分不到 2%；响应缓存只对重复下载有用，而 hive 里的超集已经能就地推出子集；用户也不愿装 Redis 服务端。
- **保留子进程，只修 numba 缓存**：改动最小。否掉：子进程的冷 TLS 连接和导入开销还在；成对实测里线程池的 SDK 请求累计时间也更短。
- **两个槽各开一条 gRPC 连接**：经过代理时单条连接可能有带宽上限。否掉：小样本 4 对交替（dte2 两天，两路并发）互有胜负（各开 8.8 / 7.7 / 11.9 / 5.1 s，共用 7.9 / 7.8 / 10.3 / 8.5 s），没有稳定差别，保持共用一条。
- **保留跨进程文件锁当请求槽**：研究代码在另一个进程里调用 `load_range` 时，总在途数仍封顶。否掉：同一账户本来就只允许一个下载进程（`SingleSession`），文件锁的 50 ms 轮询和每次开文件是纯开销；`load_range` 下载时也进 `SingleSession`。

## Consequences

- **收益**：同样日期、新旧代码成对交替（旧代码用 `git worktree` 检出 main）：
  - QQQ 1m dte2 四天 147 万行，2 对：旧 18.8 / 16.5 s，新 10.5 / 10.0 s。
  - QQQ、IWM、SOXL dte2 两天 151 万行，3 对：旧 18.6 / 19.0 / 16.1 s，新 15.6 / 16.6 / 9.3 s，平均 17.9 → 13.8 s。
  - 输出按键排序后逐值相等，行数和表结构相同。
  - 槽占用追踪：下载期两个槽占用 95–99%，解码 2.4–2.6 s 里 2.0–2.2 s 与在途请求重叠，最后一次放槽后收尾 0.5 s。下载与处理已经互不等待。
- **代价**：解码挪回主进程，本进程 CPU 从约 5.7 s 升到约 9 s（Windows 统计不到子进程 CPU，旧数字偏低）。`Downloader` 构造参数不兼容：调用方不能再传 `rpm=`、`client_factory=`；CLI 没有 `--rpm` 了。别的进程里没进 `SingleSession` 就直接请求的程序，不再受本机槽数约束。
- **剩下的瓶颈在服务端和网络**：dte2 单日请求的首包等待 2–8 s，传输 1.3–3.3 MB/s；两路并发时，后一个请求的首包常要等前一个传完，像是同一账户的请求在服务端排成串行。客户端只能靠收紧 `--max-dte`、`--window`、`--right` 少要数据，或给 `*.thetadata.us` 换代理路由。
- **重访条件**：服务端放开同账户并行处理，或换到 Standard 以上档位（4 槽及以上）时，重测共用连接和槽数。
- **验证**：在 `IB2/test` 运行 `python -B -m unittest discover -s . -p "test_*.py"`（82 项）。`test_thetadl_intraday` 的逐日线程用例检查在途峰值等于槽数，且日子分到了多个线程。实测脚本在 `IB2/sellput/explore/redis_dl/`：`bench.py` 做新旧 A/B 和槽占用追踪，`net_probe.py` 只收不解码、量首包和吞吐。
