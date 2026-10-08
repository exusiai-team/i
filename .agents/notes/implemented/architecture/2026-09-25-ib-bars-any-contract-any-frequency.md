# Agent Note: IB 历史 bar：任意合约 / 区间 / 频率，几个函数拿到精确区间

Status: implemented

## Problem

需求是"给我 X 合约 Y 区间 Z 频率的 bar，不多不少，存成 parquet"，第一次是 SOXL 日线
`2024-01-01..2026-09-01`（975 自然日），之后要覆盖任意合约（STK/ETF/IND/CASH/FUT/CONTFUT/港股）和
`1 secs`..`1 month` 全部粒度。最初的探索脚本 `durationStr="1 M"` 按自然日循环：逐日请求会撞上约 60 次 / 10 分钟的限流，
`min(end_dt, now)` 跨年时会悄悄截断区间，返回的 bar 直接 append、没有出口裁剪，`if not bars: break` 让
"这段真的没有 bar"与"请求没成功"分不开。

`reqHistoricalData` 的 duration 语义与报错方式有一批只能靠实测知道的坑（2026-09-25，Gateway 10.51）：

| 现象 | 实测 |
|---|---|
| 日线只认 Step-Size 档 | `1 D / 2 D / 1 W / 1 M / 1 Y` 正常（1 根 / 2 根 / ≤5 根 / ≈21 根 / 252 根）；`366 D`、`730 D` 报 `Error 366` 且拖到超时；`365 D` **不报错**，但被当成 365 根 bar（≈1.45 自然年） |
| `endDateTime` 对日线是排他的 | 传 8/20 00:00 只返回到 8/19 |
| `endDateTime` 不能在未来 | 传 2027-01-01 → `Error 162` |
| 日内 duration 按**交易时间**往回数 | `5 mins` + `1 D` 截止周一 00:00 → 返回上周五 78 根；`86400 S` → 288 根（24h 交易时间，跨 4 天） |
| 非美东交易所的日线会被截出半根 | 700@SEHK 截止 `9/21 00:00 ET`（= 港股 12:00）→ 返回一根 `9/21` 的盘中 bar |
| 错误被 ib_async 静默吞成空列表 | FX 用 `TRADES` → Error 162 "No historical market data…"，默认配置下调用方只看到 `[]` |
| 超时也是空列表 | ib_async 超时后 `bars.clear()` 再返回，和"这段没数据"不可区分 |
| "没数据"的文案被本地化 | Error 162 的消息是字面 `\uXXXX` 转义串，解码后是"历史市场数据查询未返回数据" |
| 周/月 bar 被 endDateTime 截断 | 截止周三请求 `1 week` → 最后一根是周一~周二的半周 bar |
| 连续期货不接受 endDateTime | `CONTFUT` 带任何 endDateTime → Error 10339 |

## Decision

`IB2/download/ibdata.py` 只保留**实测过的 IB 行为**，由几个函数加 `main()` 组成；入口是改 `main()` 里的局部变量后直接运行，
库调用是 `fetch(ib, contract, start, end, bar, what, rth)`。

- **`STEPS` 是唯一的 duration 来源。** 只用 IB "Step Sizes" 表里的档（`60 S`..`1 Y`），从不拼自定义天数；
  每行带"保证能回看的最短跨度"（`1 M` 按最短的月算 28 天）和适用的 bar 秒数上下限。下限按实测放宽，
  选档规则与实测数据见 [ib-bars-fixed-chunks-serial](2026-09-26-ib-bars-fixed-chunks-serial.md)。
- **`plan(start, end, bar_sec)` 预切块。** 把 `[start, min(end, now))` 从后往前切成 `(排他终点, duration)`，
  每块只靠自己的请求覆盖；`fetch` 把各块结果按 key 去重、按 `[start, end)` 截取、排序。
  "不多不少"是出口的结构性质，不依赖 IB 多给还是少给。请求永远不落在未来（`min(end, now)`），全在未来的区间不发请求。
- **区间语义。** `date` = 整天（含 `end` 当天，内部 `end + 1 天` 作排他终点）；`datetime` = 瞬时（不含 `end`），
  naive datetime 按交易所时区解释；日及以上粒度把 datetime 截成日期。
- **合约与时区。** `qualifyContracts` 失败抛 `ValueError("cannot qualify …")`；`FUT/OPT/FOP/WAR` 自动 `includeExpired=True`；
  `reqContractDetails` 的 `timeZoneId` 决定日界（缺失回落 `US/Eastern`），否则港股日线会被截出半根。
- **`hist()` 把"空"压成一种含义。** 只在单次请求期间打开 `ib.RaiseRequestErrors`：
  Error 162 且（解码后）含 "query returned no data" / "查询未返回数据" → 返回 `[]`；
  空结果且耗时 ≥ 0.95 × `timeout`（默认 60s）→ `TimeoutError`；其余 `RequestError` 与超时一律重试，3 次后抛出。
- **`formatDate=1`、`whatToShow` 默认 `"TRADES"`。** 日内 `date` 列是 bar 起点，`Datetime(us, <交易所时区>)`
  （SOXL → `US/Eastern`，700 → `Hongkong`）；日/周/月是 `pl.Date`（交易日）。FX / CMDTY 必须显式传 `"MIDPOINT"`，
  否则 IB 报 162、`hist` 抛错，不会被当成空数据。
- **周/月由日线本地聚合（`resample`）。** 自然周（周一起）/ 自然月，标签取期内最后一个交易日；`vwap` 按量加权，无量（MIDPOINT）取均值。
- **丢掉还没走完的 bar（`drop_forming`，默认开）。** 日内丢 `起点 + bar 长度 > now` 的；日线按 `liquidHours`
  （`rth=False` 用 `tradingHours`）里今天的收盘时刻判断，半日市自动 13:00，拿不到用 16:00；周/月丢包含今天的那一期。
- **CONTFUT 只发一次请求**（`endDateTime=""`）；`plan` 切出多于一块就抛 `ValueError`，提示改用带到期日的 `FUT`。
- **落盘 schema 固定**：`date, symbol, open, high, low, close, volume, vwap, bar_count`（`vwap` 取 `BarData.average`）。
  默认文件名 `<label>[_<secType>]_<bar>[_<what>][_ETH]_<start>_<end>.parquet`，股票日线是 `data/ib/SOXL_1d_20240101_20260901.parquet`。

## Alternatives considered

- **自造 `f"{days} D"` 一次覆盖任意长度。** 最强的理由是省掉整张档位表和切块推理。否掉是因为实测两种失败都不可接受：
  `366 D` 硬报 `Error 366`，`365 D` 却静默返回 365 根 bar。语义不可依赖的返回值比报错更危险。
- **逐日循环（一天一请求，再挑当天那根）。** 最强的理由是逻辑最直白、天然不多不少。否掉是因为 975 自然日要 975 次请求，直接撞限流。
- **从 `start` 往 `end` 正向翻页。** 最强的理由是顺序直觉、便于续传。否掉是因为 IB 的 duration 是"从 endDateTime 往回"，
  正向必须先猜每页装多少根；往回切没有这个未知量。
- **一次 `"2 Y"` 吃下全部（实测 10.51 接受并返回 502 根）。** 最强的理由是往返最少。否掉是因为它不在 Step-Size 表里，
  网关容忍不等于可用，换个版本就是 `Error 366`。
- **周/月直接请求 IB 原生 `1 week` / `1 month`。** 最强的理由是口径 100% 是 IB 的。否掉是因为 IB 在 endDateTime 处截断当期，
  每个接缝都会产出半根；而日线聚合出的整周 / 整月与原生 bar OHLCV 逐根一致（实测 15 周 + 19 个月）。
- **保留 ib_async 默认（错误吞成空列表），靠日志发现问题。** 最强的理由是不改库的全局行为。否掉是因为这正是
  [market-data-failure-must-be-visible](../bug-fix/2026-09-18-market-data-failure-must-be-visible.md) 否过的模式：
  FX 用错 `whatToShow` 会被读成"这段没数据"。开关只在单次请求期间打开，不影响同一连接上的其它调用。
- **参数对象 `Args` / `Job` + 闭环校验（`validate_frame`、读回 `equals()`、JSON manifest、`coverage_report`、
  `strict` / `IncompleteFetchError`、5 个退出码、`max_pages`）。** 最强的理由是每个落盘文件都有自证，
  "拿了一半就走"和"确实没有数据"被显式分开。用户明确说这些防御没必要：区间、去重、排序已由出口截取保证，
  schema 在构建 DataFrame 时固定，polars 写完不必读回；预切块之后也不存在"残缺但安静返回"的翻页状态。
  入口改成 `main()` 里的局部变量，是因为用户习惯直接运行文件，不用命令行参数。
- **按"本页最早那根 bar"推进的翻页器（`walk`）。** 最强的理由是非空页不需要信任各档回看跨度。
  被 `plan` 取代，理由见 [ib-bars-fixed-chunks-serial](2026-09-26-ib-bars-fixed-chunks-serial.md)。

## Consequences

- **收益**：一个 `fetch` 覆盖 STK/ETF/IND/CASH/FUT（含已到期）/CONTFUT/港股，`1 secs`..`1 month` 全部粒度；
  "空"只剩一种含义（IB 明确说无数据），失败、超时、错参数都会抛出；非美东交易所的日线不会混进半根；半日市不会误剔已收盘的日线。
  模块约 220 行。
- **代价与已知上限**：
  - 永久性错误（200 / 321 / 10339 等）也会重试 2 次，最多白等 6 秒。
  - 没有退出码和 manifest，批量调用方要自己捕获异常、自己检查空表。
  - 周/月在"周五收盘后到周末"也会丢本周那根，偏保守；`end` 落在某期中间时，最后一期仍是半期。
  - 周/月依赖日线，`whatToShow` 为 `BID_ASK` 等非 OHLC 口径时聚合出的 OHLC 没有意义。
  - 日线收盘价是官方收盘竞价价，与当日最后一根日内 bar 的 close 可能不同（实测 SOXL 差 0.15），跨频率对账只能对 O/H/L/量。
  - 已到期合约的 `reqContractDetails` 可能不给 `timeZoneId`，此时日线按美东切日界；出现非美东已到期合约的日线需求时要重访。
  - `CONTFUT` 只能单请求，长历史要改用具体到期的 `FUT` 自行拼接。

## Verification

- 离线：`python -m unittest IB2/test/test_ibdata.py`（16 例）。假网关按"按交易日计数"和"按墙钟计数"两种语义，
  断言日线、日内结果与交易日历逐根一致：跨年、假日起点、上市前、全未来区间不发请求、只用 Step-Size 档、
  半开 datetime 边界、本地化 no-data、其它错误重试后抛、超时不当空、CONTFUT、默认 TRADES、周月聚合、默认文件名。
- 真机（Gateway 10.51）：SOXL 日线 `2024-01-01..2026-09-01` → 669 行，零重复、已排序、OHLC 关系成立；
  区间内 697 个周内日缺的 28 个逐个核对全部是 NYSE 休市日（含 2025-01-09 卡特国葬日）。这份 669 行 parquet 是后续改动的 oracle。
  另验过：SOXL 5 分钟每天 78 根、`10:00..11:00` 1 分钟 60 根、1 小时含盘前盘后 16 根/天、周线 / 月线与原生 bar 一致、
  上市前区间收敛到 2010-03-11；EURUSD（MIDPOINT）；SPX（US/Central）；700@SEHK 日线与 5 分钟（68 根：午休 + 收盘竞价）；
  ES 202612 与已到期 ES 202509 的 1 小时；ES CONTFUT 日线 17 根；EURUSD 用 TRADES 抛 `RequestError`。
