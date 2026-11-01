# IB2/live 关键路径与盘中规矩

改 `broker/`、`signal/` 时照做。回测侧的高负载规范见 [../PERFORMANCE.md](../PERFORMANCE.md)。
**关键路径** = 开仓时刻 → 单子送出 IB。数字来自 2026-10-30 paper 网关实测（nautilus_trader 2.0.0rc8，IWM 11/03 put 价差，每次 1 组真单）。

## 一、预算

| 段 | 实测 | 在不在关键路径 |
|---|---|---|
| 开仓时刻 → 目标单 / 送出 | 14–17 ms / 17–19 ms | 在：Python 侧整条不到 20 ms，超出就是有网络等待混进来了 |
| 送出 → IB 接受 | 0.85–2.4 s | IB 端，管不了 |
| 进程启动 → 策略开始 | 0.8 s | 不在 |
| 门槛（日线缓存命中 / 过期重拉） | 0.013 s / ≈ 1.5 s | 不在：启动时算 |
| 点名请求 43 个合约 → 到齐 39 个；订阅 → 37 个有双边报价 | 2.8–3.0 s；1.6 s | 不在：开仓前 `PREFETCH` 预取 |

## 二、量

1. 分段耗时从流水 `live/runs/<日期>.jsonl` 相邻两行的毫秒时间戳算：start → streams → gate → prefetch → chain → plan → submit →
   order（Submitted / Accepted / Updated / Filled）→ reprice → done（dry 在 plan 之后记一行 dry）。
2. Python 侧用 pyinstrument 单测一段，脚本放 `IB2/temp/`，输入取流水里 plan 那行的链快照。
3. 网关侧看 `runs/nautilus-<日期>.log` 的时间戳：Building → Connected data / execution → Trader started。
4. 真单走定时路径量：`--stream <流> --qty 1`（20 秒后开仓）或 `--at HH:MM:SS`，同一天重复试单加 `--allow-repeat`。
5. 改了链路就用 paper 真单重量一遍，更新第一节的数字。

## 三、规矩

- **关键路径上只取快照、出单。** 网络请求、读写 parquet、建合约都提前：门槛只依赖前一交易日日线，启动时算；链与报价在开仓前
  `PREFETCH` 取好、订阅好（到点取快照也贴近回测"该分钟截至的最后有效报价"的口径）。试单走同一条路径，不另写分支。
- **合约点名请求。** `request_instruments(params={"ib_contracts": ...})` 拿带行权价的合约字典，38 个约 4 秒；
  `build_options_chain` 建 IWM 0–5 天的整条链 60 秒内建不完。
- **价差本地建。** 腿已在缓存里时 `request_instrument(new_generic_spread_id(...))` 在本地建 BAG，约 1 ms。
- **单子终结就收工。** 真单全部成交、被撤或被拒，dry 挂单期满，都立即停节点。
- **订单状态只靠事件本身记**（成交量累加 `last_qty`、改价看 `OrderUpdated.price`），读 cache 放在定时器回调里：
  `on_order_event` 分发时 Rust 端正可变借用 cache，在里面读会抛 `Already mutably borrowed`。
- **组合单挂 DAY，到 `Job.till` 由执行端撤。** IB 对 GTD 组合单回 inactive、不给错误码。
- **启动前预加载当天全部组合单的价差合约**（`broker/node.today_spreads`）：rc8 执行端连接时只为一种价差加载合约，
  当天有两种以上不同腿的组合单时启动对账找不到其余合约，节点起不来。对账失败而日志没写原因时，开
  `LoggerConfig(stdout_level=LogLevel.TRACE)`，看失败前最后收到的 IB 消息号（101 = 已完成订单、61 = 持仓）。
- **改单被拒就停跟价。** 中文界面的网关把 `deltaNeutralOrderType` 回传成中文，适配层改单时原样带回，IB 拒改（"包含非 ASCII 符号"）；
  连续 `MAX_REJECTS` 次被拒就按原价挂到期满。跟价公式见 `signal/iwmw.work_limit`。
- **外层 `timeout` 要长于挂单期。** 进程被杀时单子留在 IB 上，DAY 单要到收盘才失效。
- **日志一律 UTF-8。** `main.py` 把 stdout / stderr 切到 UTF-8（Windows 重定向时 Python 默认写 GBK，会和 Rust 日志的 UTF-8 混在一个文件里），
  写文件时关颜色码（`LoggerConfig(is_colored=False)`）。
