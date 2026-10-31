# Agent Note: ThetaData 按订阅档决定历史起点与请求槽数——N 个跨进程文件锁、N 个网络线程共用一个 client

Status: implemented

## Problem

用户订阅了一个月 Options Value（见 [IB2/TODO.md](https://github.com/silverwolfxai/i/blob/d2c6e57/IB2/TODO.md)、issue #5），要在 30 天内下完 2020 起的 EOD 和 1 分钟报价。
[FREE 单请求流水线](2026-09-29-thetadata-free-serial-pipeline.md) 有两处写死的免费档假设：

- `FIRST = date(2023, 6, 1)`：`plan_series` 和 `load_range` 把起点截到 2023-06，Value 能拿的 2020-01 → 2023-05 根本不会被请求。
- 网络并发固定为 1：单个文件锁 `thetadata-free-request.lock` 加一个主线程生产者；`Downloader` 的计数、`limits`、`timings` 没有加锁。
  Value 的账户并发是 2，只用 1 个槽等于浪费一半订阅期。

## Decision

### 档位从哪来

`thetadl.TIERS` 记录四档的（SDK `options_subscription` 代码，历史起点，账户并发）：

| 档 | 代码 | 起点 | 并发 |
|---|---|---|---|
| free | 0 | 2023-06-01 | 1 |
| value | 1 | 2020-01-01 | 2 |
| standard | 2 | 2016-01-01 | 4 |
| pro | 3 | 2012-06-01 | 8 |

value = 1 是 2026-10-08 用真实 Value 账户认证后读到的；其余代码按档位顺序推定，没有实测。

- 档位由 CLI `--tier` 或环境变量 `THETADATA_TIER` 声明，默认 free。模块常量 `FIRST`、`SLOTS` 取声明档位的值，`opt/data.py`、`earn.py` 照旧导入 `FIRST`。
- `--plan` 不联网，所以档位不能靠认证得知；输出里写明"订阅档、起点、网络并发"。
- 认证后 `check_tier` 核对 `options_subscription`：账户低于声明档位直接退出，避免按错误的起点和并发发请求；账户高于声明档位不报错（用户可能有意少用槽）。
- `--slots` 可以小于档位并发，不能大于。

### N 个请求槽

2026-10-31 起槽改成进程内信号量，跨进程文件锁与 `--rpm` 已删除，见[单进程线程池](../architecture/2026-10-31-thetadl-single-process-thread-pool.md)；本节保留当时的理由。

`request_slot(rpm, slots)` 依次尝试 `%TEMP%/thetadata-request.<i>.lock`（i = 0..N-1）的非阻塞 OS 文件锁，拿到任意一个即发请求，SDK 读完响应流才释放；全满时每 50 ms 重试。

- 每次 `open` 都是独立的文件描述，POSIX flock 和 Windows msvcrt 在同一进程的不同线程之间同样互斥，所以线程和进程共用一套槽，不需要再叠一层进程内互斥量。
- 不同进程用不同的 N 时，总在途数不超过其中最大的 N；同一账户只开一个下载进程（`SingleSession`），这个情况只出现在研究代码顺手调用 `load_range` 时。
- `--rpm` 的下次开始时间存在 `thetadata-request.lock`，短暂加锁预留时间片后在锁外等待，不占着别的槽。

### 下载器

`Downloader(slots=N)` 起 N 个网络线程，从同一个任务迭代器领任务；一个后台线程写盘。`--workers` 仍是"已下载、待写盘的结果上限"，在请求前占名额，所以 `workers=1` 时下载与写盘严格串行，与旧基线一致。

- 盘中逐日端点（分钟报价）的瓶颈是 SDK 的 Python 解码，线程受 GIL 限制不加速，改用共享登录会话的子进程，见[盘中子命令](../feature/2026-10-08-thetadata-intraday-endpoints.md)。下面说的线程模型适用于 EOD 端点。
  2026-10-11 起解码换成 numba，收完响应流就提前放槽，见[换掉官方 SDK 的逐值解码](2026-10-11-thetadata-fast-decode-network-first.md)。
- N 个线程共用一个 `ThetaClient`。SDK 每次调用都走同一个 gRPC channel 发一元流式请求，gRPC Python 的 channel 和 stub 是线程安全的；2026-10-08 的 1 / 2 槽实测见 Consequences。
- 计数（`requests`、`retried`、`resumed_parts`、`skipped`）、`limits`、`timings` 都在 `Downloader._lock` 内修改。
- `PERMISSION_DENIED` 让所有网络线程领完手上的任务后停止；`stopped` 是还没被领走的任务数，已经在途的那一个照常记成失败。

## Alternatives considered

- **每个网络线程一个 client**：彻底避开线程安全问题。否掉：每个 client 都要单独做一次 HTTPS 认证、开一条 gRPC 连接；gRPC channel 本来就为多线程共用设计，没有证据说明 SDK 在其上加了非线程安全的状态。
- **用一个文件锁里存计数器实现 N 槽**：只有一个锁文件。否掉：持有者崩溃时计数不会自动回收，要另写过期清理；N 个锁文件由 OS 在进程退出时自动释放，沿用了旧锁"进程异常退出由 OS 释放"的性质。
- **认证后自动读档位，不让用户声明**：少一个参数。否掉：`--plan` 和缓存命中时按规定不创建认证客户端，读不到档位，计划里的起点就会和真正下载时不一致。声明加认证后核对，两头都成立。
- **把 `--workers` 直接当网络并发**：改动最小。否掉：旧笔记已经规定 `--workers` 只控制在途结果，混用会让用户以为 `--workers 8` 能开 8 个请求；网络并发单独由档位和 `--slots` 决定。

## Consequences

- **收益**：Value 档 2 个请求同时在途，起点放到 2020-01-01。旧命令不加参数时行为不变（free、1 槽、2023-06 起），原有单测全部通过。
- **代价**：多了一个需要声明的档位；用户在自己电脑上下 Value 数据时要加 `--tier value` 或设 `THETADATA_TIER=value`，否则仍按免费档截到 2023-06。
  free / standard / pro 的 SDK 代码是推定的，`check_tier` 对它们的判断未经实测。
- **测试**：`test_thetadl_pipeline.py` 新增 2 槽同时占用且第 3 个等待、出错后释放、下载器在途峰值等于槽数、denied 停止全部槽、档位起点与 `check_tier`。
  依赖单槽的旧测试显式传 `slots=1`，在 `THETADATA_TIER=value` 下也通过。
