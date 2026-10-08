# Agent Note: 回测多进程撑爆内存——Book 改零拷贝切片，进程数按可用内存定

Status: implemented

## Problem

2026-09-28，在完整的 SPXW 数据上跑 `s01_verticals.py`，开了 10 个 worker。机器物理内存 32 GB，任务把内存耗尽，会话崩溃。

- **单个 worker 实测 4.8 GB RSS**，原因有三：
  - SPXW 加工后的链有 980 万行；
  - `Book` 用 `partition_by` 按日期、按到期各复制一份全表；
  - 载入时读了全部 16 列。
- **连带后果**：
  - 后台的 ThetaData 下载队列一起死掉；
  - 旧下载器非原子写入，留下一个 0 字节的 VIX parquet，现行下载流程见 [ThetaData 免费档串行流水线](../process/2026-09-29-thetadata-free-serial-pipeline.md)，数据布局见 [IB2 布局与数据下载](../architecture/2026-09-28-ib2-layout-data-download-explore.md)。

## Decision

- **`bt.lean()`**：只保留回测要用的列（`bt.COLS`）。价格、IV、delta、F、T 转成 float32；`right` 转成 `Enum["C","P"]`。`strike` 保持 float64，因为腿是按行权价精确匹配的。
- **`bt._Slices`**：表按日期排序一次，另按到期排序一次，然后记下每个键的 (offset, len)。取子表用零拷贝切片，不再用 `partition_by` 复制。`Book.by_date`、`Book.by_exp` 的对外用法（`get`、`[]`、`in`）不变。
- **`books.book()`**：读缓存时只读 `COLS`。
- **`books.safe_workers(per_worker_gb, reserve_gb=6, cap)`**：按当前可用内存算进程数。Windows 没有 fork，每个 worker 都要各自载入一份数据。扫描脚本默认值：
  - SPXW：`safe_workers(3.5)`；
  - ETF、VIX：`safe_workers(1.5)`。
- 修完后，SPXW 单个 worker 实测 3.0 GB。

## Alternatives considered

- **共享内存或 fork**：只载入一份，最省内存。但 Windows 的 multiprocessing 只有 spawn；把 polars 表放进共享内存要改掉整套读取路径，改动大。
- **丢掉深度价内和远端的行**：行数能少一大半。否掉的原因：崩盘时短腿会变成深度价内，路径盯市需要这些报价，丢掉会让最坏情况的回测失真。
- **固定写一个较小的进程数**：最简单。但可用内存取决于当时还在跑什么，比如下载进程、其它回测。按实测可用内存算更稳。

## Consequences

**收益**
- 单个 worker 内存从 4.8 GB 降到 3.0 GB。
- 进程数不会再超过机器能承受的数量；5–10 个 worker 并行时，扫描速度和原来相当。

**代价**
- 价格改成 float32 后有 1e-7 量级的相对误差。例如手算核对 195.2 变成 195.19995，对结论没有影响。
- 单个 SPXW worker 仍要约 3 GB。要是再加数据（更长的到期、更多年份），需要重新测单进程内存，并调整 `per_worker_gb`。

## Verification

- `python IB2/sellput/explore/opt/t_engine.py`：一笔 SPXW put 价差的止盈平仓和到期结算，与手算一致（195.2 / 357.6 美元，误差在 float32 精度内）。
- 内存实测：在 `IB2/sellput/explore/opt/` 下运行 `python -c "import psutil,os,gc; from books import book; b=book('SPXW',60); gc.collect(); print(psutil.Process(os.getpid()).memory_info().rss/1e9)"`，约 3.0。
