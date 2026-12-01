# Agent Note: ThetaData 原始文件改存 thetadatadx 原生格式，视图按文件分派两种格式

Status: implemented

## Problem

[换成 thetadatadx](../process/2026-11-30-thetadata-client-thetadatadx.md) 时，`tdxclient.to_official` 把 thetadatadx 的输出逐位还原成官方 SDK 格式再落盘，好处是 86 GB 旧文件与读取代码都不用动。
用户同日改定：不要这层转换，原始文件直接存 thetadatadx 原生格式；读取统一经视图，原始格式以后再变只改视图。
同时定了：已有文件原地改写（IB3 的 28 个直接读原始文件的冻结脚本此后不能运行）；下载放另一台电脑、直传 HF bucket；IB3 与 IB2 保持隔离，IB3 自己写读取层。

## Decision

- 下载落盘的是 thetadatadx 原生格式：`date`（YYYYMMDD 整数）+ `ms_of_day` / `created_ms_of_day`（美东毫秒）、整数 `expiration`、`right` 为 `C` / `P`、Int32、价格没有浮点尾差、"没有价格"为 0。`tdxclient.Client(official=False)` 是默认；`official=True` 只给核对用。
- `thetadl` 读已有文件的每一处按文件 schema 分派（`_native`）：视图 `_slim_option` / `_slim_quote` / `_slim_oi`、`_day`、`_day_between`、`_clock`、`_is_raw`、`_subset`。`_subset` 本来就逐文件接视图再拼，同一次读取可以混两种文件。
- 过渡期视图把原生价格还原成官方值（`_cents`：整数 × 0.01；`_quote_price`：报价"价格 0 且元数据全 0"→ NaN；EOD 不还原），新旧文件的视图逐值相同，研究与回测结果不因下载格式变化。本机数据全部换成原生格式后（DOWNLOAD.md 二 C3）删掉官方分支与还原，那一次再做 bitcheck。
- `hive.compact` 不把两种格式的月份拼进同一个区间文件（`_split_by_schema`），同一年可以有两个区间文件。
- 新端点（`option-trade-quote`、`option-greeks1`、`option-quote-band`）只有原生格式，视图只认原生格式。
- 落盘与迁移的分工、下载优先级与下载机命令写在 `IB2/DOWNLOAD.md`（清单正本）。

## Alternatives considered

- **保留转换层、落盘官方格式**（上一篇的做法）：旧文件与读取代码零改动，已验证逐位相同。否掉：用户要求原始格式不受旧 SDK 约束，以后换源只改视图；转换层要长期维护经验规则。
- **新格式写新数据集目录，旧目录冻结只读**：IB3 冻结脚本可继续复现。否掉：用户选原地改写，接受冻结脚本失效，换取目录结构不变、不多存一份。
- **本机把 86 GB 转换成原生格式再上传**：不占 API，几个小时。否掉：下载机同时往 bucket 写，两个写入方会互相覆盖；改由下载机最后重下（Value 档也能做）、本机从 bucket 同步。

## Consequences

- **收益**：原始文件不再绑定官方 SDK 的格式与解码尾差；读取只经视图，以后换格式或换源只改视图一处。
- **代价**：
  - 过渡期视图有两条分支与一套还原规则，直到本机数据全部换成原生格式。
  - IB3 的 `research/runs/` 27 个与 `live/verify.py` 直接按官方列读文件，数据换成原生格式后不能再运行，以前的册结果不能复现（用户 2026-11-30 接受）。
  - 原生格式的"没有价格"是 0，视图里还原成 NaN 靠经验规则（见 `tdxclient.py` 文件头）。
- **验证**：QQQ 1 分钟 2024-03、VIX 1 分钟 2026-06、AAPL EOD 2020-05、QQQ OI 2021-07 按原生格式重下，视图与 `data/extra` 旧文件逐值相同；IB2 代表档（IWMWG60、VS15、SOXLF、QQQW）bitcheck 36 表相同；`test_thetadl_native.py` 覆盖两种格式视图、混放分区、compact 分段、新端点命名与视图。

> 2026-12-01 数据全部换成原生格式后，过渡期的双格式视图与价格还原（第二、三条）被[视图只认原生格式](2026-12-01-thetadata-native-only-views.md)取代："没有价格"不再还原成 NaN，原样为 0。落盘原生格式、读取只经视图的部分仍成立。

相关：[换成 thetadatadx](../process/2026-11-30-thetadata-client-thetadatadx.md)、[原始存储与读取视图](2026-09-30-thetadata-raw-storage-read-views.md)。
