# Agent Note: ThetaData 下载换掉官方 SDK 的逐值解码，收完流就放槽，断流立即重连；之后的瓶颈是网络

Status: implemented

## Problem

2026-10-11 Value 订阅期的盘中报价（`option-quote`，SPY / IWM 1 分钟全天）下载慢，拖住了整体进度。
官方 wheel `thetadata` 1.0.14（PyPI 最新，`py3-none-any` 纯 Python）的 `ThetaClient._convert_response_stream` 逐值处理：每个值调一次 `HasField` 判型，每个时间戳建一个 `datetime` 再 `astimezone`，单核约 4 万行/秒。
它还边收边解。gRPC 同步流只在消费方取下一条时才收下一条，解码慢就把 HTTP/2 窗口占着，服务端发不出去，流被拉长。

pyinstrument 剖析一次真实的 SPY 全天请求（dte10）：27 s 里 15 s 在 gRPC `__next__` 等网络，8 s 在 SDK 解码循环本身。
同一份录下的响应（2,350 条消息、91.9 万行）离线解码要 22.2 s，内存增量 379 MB。
盘中报价每条消息是一个合约的全天（391 行 × 13 列），解码量远大于 [FREE 时期否掉锁外解码](2026-09-29-thetadata-free-serial-pipeline.md) 时测的 EOD 小请求。

同时网络本身也慢、也不稳。本机到 `mdds-01.thetadata.us` 的流量走 mihomo（Sparkle）TUN 的 `MATCH → 🐟 漏网之鱼` 节点，只收不解码的吞吐在 0.02–1.3 MB/s 之间。
连接常被切断（`UNAVAILABLE: Stream removed (End of TCP stream)`），250 行的股票 EOD 请求 6 次断 2 次；会话不受影响，下一次请求照常成功。
原来这类错误按瞬时错误走 5/10/20/40 s 退避，整天从头重发。

## Decision

> 2026-11-30 起，下面「解码」与「请求槽：收完流就放」两节已被[换成 thetadatadx](2026-11-30-thetadata-client-thetadatadx.md) 取代：`thetadecode.py` 与 `_stream_received` 已删除，解码在 thetadatadx（Rust）里做。「断流：立即重连」与「下载规范」仍有效。本篇保留，作为"为什么当时自写解码"和那次剖析的记录。

### 解码：`download/thetadecode.py`

`thetadecode.install(client, received)` 只替换这个 client 实例的 `_convert_response_stream`，SDK 类本身不动。`thetadl.make_client` 建 client 时自动装上（原来的子进程入口 `SharedSession` 已删除，见[单进程线程池](../architecture/2026-10-31-thetadl-single-process-thread-pool.md)）。

- 先 `list(response_stream)` 收完整条流，再调 `received()`，然后解码。
- 解码用 numba 一次扫完 protobuf 线格式（`DataTable` → `DataValueList` → `DataValue` oneof），按列建 Arrow 数组。输出与 SDK 逐值、逐类型、逐行序相同；zstd 19 落盘的 parquet 字节也相同。
- 解析照 protobuf 规则：同一 oneof 子消息重复出现时合并，换成别的 oneof 字段就清空，线类型不符的字段当未知字段跳过；`price.type` 的负下标与 Python 列表一样从尾部取。
- 遇到以下情形，整条流交回 SDK 原实现，结果和报错都和原来一样：SDK 会报错，或类型要靠 Python 列表推断（同一列混了几种值、全空列、一列里混纽约与 UTC、各表表头不一致或重复、值比表头少、`price.type` 越界、非法 UTF-8、未知压缩算法）。
- 没装 numba 时 `install` 原样返回 client，并在 stderr 打一行提示，沿用 SDK 解码。

### 请求槽：收完流就放

`request_slot` 进入时把一次性的 `release` 放进线程局部 `_LOCAL.release_slot`，`thetadl._stream_received` 即 `received` 钩子。thetadecode 收完流后调用它，槽立刻还回去，解码、写分片与下一个请求重叠。

- 槽在 `with` 退出时照常兜底释放，释放只发生一次。
- `_isolate` 一个槽里要连发多次请求（列到期日、逐到期、逐行权价），进入时先摘掉钩子，槽留到全部发完，在途请求数仍不超过账户并发。

### 断流：立即重连

`_kind` 把 `Stream removed` / `End of TCP stream` 分成单独的 `dropped`。`Downloader._call` 另给 `DROP_RETRIES = 10` 次、间隔 `DROP_PAUSE = 1.0` 秒的快速重发，日志写 `reconnect`；用完后再按瞬时错误的 `--retries` 指数退避。

### 下载规范

写进 `IB2/PERFORMANCE.md` 四「ThetaData 下载」，`IB2/AGENTS.md` 四的下载规则链过去：慢先查网络再查代码，建 client 只经 `make_client`，收流循环里不做逐值 Python 工作，快慢用成对实测比较。

## Alternatives considered

- **沿用官方 SDK 解码，只靠多进程摊 CPU**：不碰 SDK 私有函数，升级零风险；[两个槽用两个子进程](../feature/2026-10-08-thetadata-intraday-endpoints.md) 已经把两个核用上。否掉：每个子进程仍是约 4 万行/秒（实测边收边解最快约 5.8 万行/秒），单日 SPY 至少约 18 s，网络好时客户端就是瓶颈。Value 只有 2 个槽，加进程不能加并发。
- **复用 2026-09-30 的 [fast_decode.py](../../../../IB2/sellput/explore/theta_benchmark/20260930/fast_decode.py) 原型**：已有逐值等价测试。否掉：它虽然一次 C 级解析全部消息，但每个单元格仍要用 Python 列表推导取属性，只快 1.6–2.3 倍，内存反而是 SDK 的 3.4 倍。盘中报价需要通用、按列、无 Python 逐值循环的解码。
- **换第三方 SDK（如 ThetaDataDx，Rust 内核）**：解码在原生代码里。否掉：非官方，登录、会话、错误码与现有 `SharedSession`、`_kind` 契约都要重验；解码问题已解决后，剩下的是网络，换 SDK 不改变网络。（2026-11-30 因 thetadecode 维护成本翻转，见[换成 thetadatadx](2026-11-30-thetadata-client-thetadatadx.md)。）
- **断流后按到期日续传（保留已收的合约，只补剩下的到期日）**：长流断在后段时只丢一小部分。否掉：实测服务端的到期日顺序不是升序（如 10-09、10-14、10-15、10-13…），同一天两次请求的原始行序也不同；补出来的行序与一次完整请求不对应，还要多一次列到期日的请求。断流多发生在请求早期，快速整天重发更简单。
- **Value 档改用 flat file 或 Bulk Quote**：flat file 一天一个整市场文件，最省请求。否掉：flat file 只开放给 Pro，且只有最近 7 个日历日（[Flat Files](https://thetadata.net/docs/Flat-Files/Getting-Started)）；Bulk Quote 要 Standard 及以上（[Subscriptions](https://http-docs.thetadata.us/Articles/Getting-Started/Subscriptions.html)）。

## Consequences

- **收益**：
  - 解码从 22.18 s（4.1 万行/秒）降到 1.15 s（80 万行/秒），内存增量从 379 MB 降到 62 MB。
  - 单日请求交替实测：SDK 62.0 / 18.7 s，新路径 9.7 / 14.0 s。下载同一天的进程 CPU 时间从 21.6 s 降到 6.3 s。
  - 断流不再等 5–40 s 退避。
  - 下载内容与旧代码逐值相同：两个槽各下 5 天、528 万行，按键排序后相等。
- **代价与已知上限**：
  - 依赖 SDK 私有的 `_convert_response_stream` 名字与 `_proto.endpoints_pb2` 的线格式，所以新增了 numba 依赖。云端 runner 要 `pip install numba`。
  - 整条流先收进内存，SPY 一天约 9 MB 压缩、解出约 110 MB 原始字节，峰值随单次请求大小增长。
  - 5 天整段的墙钟被网速波动淹没：旧 66–122 s，新 60–151 s，同一段数据差 2.5 倍。现在的上限是代理链路，代码不再是瓶颈。
- **重访条件**：
  - `thetadata` 升级（改了 `_convert_response_stream` 或 proto）时，跑 `test_thetadecode`，并用新录的真实响应逐值核对。
  - 服务端改成批量行推流时，重新剖析解码占比。
  - 换了网络路由后，重测断流率，决定 `DROP_RETRIES` 是否还需要。
  - [锁外解码否决](2026-09-29-thetadata-free-serial-pipeline.md) 只对 FREE 的 EOD 小请求成立；盘中报价由本篇接管。

## Verification

- 离线：在 `IB2/test` 运行 `python -B -m unittest test_thetadecode test_thetadl_derive test_thetadl_intraday test_thetadl_pipeline test_thetadl_raw test_theta_raw_refresh`。其中 `test_thetadecode` 的 9 项覆盖边界情形、交回 SDK、提前放槽、`dropped` 分类。
- 真实核对的做法（脚本用完已删，数字见 PR #77）：
  - 把一次请求的 `ResponseData` 序列化录下，同一份字节分别用 SDK 与 `thetadecode.decode` 解。
  - 比较 `DataFrame.equals(null_equal=True)`、Float 列的 int64 位视图、`write_parquet(**thetadl.PARQUET)` 的 sha256。

相关：[按订阅档决定起点与请求槽数](2026-10-08-thetadata-tier-n-slots.md)、[盘中子命令](../feature/2026-10-08-thetadata-intraday-endpoints.md)、[FREE 单请求流水线](2026-09-29-thetadata-free-serial-pipeline.md)。
