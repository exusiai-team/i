# IB2/live 性能：开仓链路的耗时与提速

实盘代码怎么写才快、才稳。回测侧的规范见 [../PERFORMANCE.md](../PERFORMANCE.md)，本文只管 `live/`。
数字来自 2026-10-30 在 paper 网关（nautilus_trader 2.0.0rc8，IWM 11/03 到期 put 价差，每次 1 组真单）上的实测。

## 一、先量再改

- **按流水量分段。** `live/runs/<日期>.jsonl` 每行带毫秒时间戳，分段耗时直接从相邻两行算，不另写计时代码。
  kind 依次是：start → streams → gate → prefetch → chain → plan → submit → order（Submitted / Accepted / Updated / Filled）→ reprice → done
  （dry 没有 submit 之后的几步，挂单期满记一行 dry）。
- **Python 侧用 pyinstrument 或 perf_counter 单测一段**（`temp/` 下写一次性脚本，输入取流水里 plan 那行的链快照）。
- **网关侧看 node 日志的时间戳**：Building → Connected data / execution → Trader started。
- **量关键路径要用真单走定时路径**：`--stream <流> --qty 1`（20 秒后开仓）或 `--at HH:MM:SS`，同一天重复试单加 `--allow-repeat`。

## 二、主要矛盾与成果

主要矛盾在**关键路径上排了不该排的网络等待**，不在 Python 计算。剖析结果：Python 侧整条（import 0.29 s 除外）不到 20 ms；
慢的是开仓时刻才去拉日线、请求合约、固定等报价。

| 开仓时刻 → | 改前（13:30 才取数） | 改后（启动算门槛 + 提前 2 分钟预取） |
|---|---|---|
| 目标单出来 | ≈ 11.0 s（请求合约 ≈ 3 s + 固定等报价 8 s；日线缓存过期再加 ≈ 1.5 s 且要连网） | **14–17 ms** |
| 单子送出 | ≈ 11.0 s | **17–19 ms** |
| IB 接受 | ≈ 12 s | 0.85–1.4 s（IB 端） |

三张定时路径真单的复测：12:26:54.000 → 送出 .019 → 接受 .853；12:33:24.637 → 送出 .654 → 接受 26.011；
12:37:11.6 → 送出 +2 ms → 接受 +2.4 s → 成交 +25 s。离开关键路径的几段（照常要花，但提前做完）：

| 段 | 耗时 |
|---|---|
| 进程启动 → 策略开始（连行情 + 执行端） | 0.8 s |
| 门槛（日线缓存命中 / 过期重拉） | 0.013 s / ≈ 1.5 s |
| 点名请求 43 个合约 → 到齐 39 个 | 2.8–3.0 s |
| 订阅 39 个报价 → 37 个有双边报价 | 1.6 s |

## 三、改过的痛点

1. **门槛挪到启动时算。** 门槛只依赖前一交易日的日线，与盘中无关；日线缺失也在启动时暴露，13:30 不碰 yfinance。
2. **开仓前 2 分钟预取链、订阅报价，到点只取快照。** 关键路径上只剩出目标单（2 ms）与下单。到点取快照也更贴近回测
   "该分钟截至的最后有效报价"的口径。行权价范围按预取时的现价定（put 0.92–1.02、call 0.98–1.02 × 现价），两分钟的波动远小于余量。
3. **只留一条路径。** 试单也走"预取 → 到点快照"，不另写轮询等报价的分支；试单与 13:30 量到的是同一条关键路径。
4. **不用期权链构建。** `build_options_chain` 拉 IWM 0–5 天的整条链 60 s 内拉不完；只点名请求带行权价的合约字典
   （`request_instruments(params={"ib_contracts": ...})`）。
5. **价差合约本地建。** 腿已在缓存里时 `request_instrument(new_generic_spread_id(...))` 在本地建 BAG，约 1 ms。
6. **单子终结就收工。** 真单全部成交、被撤或被拒，dry 出完目标单，都立即停 node，不空等到挂单期满。

## 四、挂单跟价（少吃亏）

挂单不死守一个价：从中间价起挂，每 5 s 按两腿最新报价重算 `iwmw.work_limit`——k 随挂单期从 0（中间价）走到 0.5（回测的限价）
再到 0.75，收的权利金不低于下单时对手价的 85%。标的跌、价差变贵时限价跟着多收；标的涨时跟着降，但不追破底线。
实测一单：起挂收 0.68（回测公式给 0.67），25 s 后按 0.68 成交，每组多收 $1。每次改价连同两腿报价写进流水（kind = reprice）。

## 五、规矩

- 盘中关键路径（开仓时刻到 submit）上不做网络请求、不读写 parquet、不建合约；能提前的都提前到启动或预取阶段。
- **`on_order_event` 等订单事件回调里不读 cache**：分发事件时 Rust 端正可变借用 cache，`self.cache.order()` 会抛
  `Already mutably borrowed`。订单状态只靠事件本身记（成交量累加 `last_qty`、改价看 `OrderUpdated.price`）；定时器回调里读 cache 没问题。
- **IB Gateway 界面用英文。** 中文界面下 IB 回传的 `deltaNeutralOrderType` 是中文，适配层改单时原样回传，IB 拒改
  （"包含非 ASCII 符号"）；时区名也会是 `台北标准时间`，要靠 `IBAPI_TIMEZONE_ALIASES` 兜。改单连续被拒 2 次就停止跟价。
- **组合单不用 GTD**：IB 回 inactive、不给错误码。挂 DAY 单，由策略到期自己撤。
- **启动前预加载当天全部组合单的价差合约**（`broker/node.today_spreads`）：rc8 执行端连接时只为一种价差加载合约，
  当天有两种以上不同腿的组合单（例如周一平周五的仓、再开周一的仓）时，启动对账找不到其余价差的合约，节点直接起不来。
  排查这类"对账失败但没有原因"的问题：开 `LoggerConfig(stdout_level=LogLevel.TRACE)`，看失败前最后收到的 IB 消息号
  （101 = 已完成订单、61 = 持仓），别凭猜。
- 同一网关上同时开几个进程时，用 `--client-base` 错开 IB client_id；撤别的进程留下的单要用同一个 client_id 连上去撤。
- 跑真单的命令不要套比挂单期还短的 `timeout`：进程被杀时单子还挂在 IB 上（DAY 单要到收盘才失效）。
- 日志一律 UTF-8：`main.py` 入口把 stdout / stderr 切到 UTF-8（Windows 重定向时 Python 默认写 GBK，与 Rust 日志的 UTF-8 混在一个文件里），
  写进文件时关 Nautilus 的颜色码（`LoggerConfig(is_colored=False)`）。
- 改了链路就用 paper 真单重量一遍，把新数字更新进第二节。
