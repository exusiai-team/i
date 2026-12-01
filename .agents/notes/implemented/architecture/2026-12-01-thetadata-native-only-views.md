# Agent Note: ThetaData 视图只认原生格式，"没有价格"原样为 0

Status: implemented

## Problem

[原始文件改存原生格式](2026-11-30-thetadata-native-raw-format.md)定的过渡期做法：`thetadl` 每个视图按文件 schema 分两支（官方 SDK 格式 / thetadatadx 原生格式），原生价格经 `_cents` 还原成官方解码的浮点尾差，报价里"没有价格"的 0 经 `_quote_price` 还原成 NaN，让新旧文件的视图逐值相同。
2026-12-01 本机与 bucket 的期权文件已全部是原生格式（DOWNLOAD.md 二 B5 / C2），这套分支与还原只剩成本：
- 每个视图两套写法，加上时区换算 `_ny` / `_clock` / `_tz_switches`、`hive._split_by_schema`、`tdxclient.to_official` 与 `convert.py`；
- 视图里的 strike 是 `_cents(strike)` 算出的列，调用方按 strike 过滤推不到读文件：QQQ 一天两条腿要先把整天 87.5 万行过一遍视图；
- NaN 在 polars 里比任何数都大，`ask > 0`、`ask >= bid` 挡不住它，"没有价格"反而更容易混进价格计算。

## Decision

- 期权原始文件只认 thetadatadx 原生格式：`date`（YYYYMMDD 整数）+ `ms_of_day` / `created_ms_of_day`、整数 `expiration`、`right` 'C' / 'P'。`thetadl._is_raw` 只认带这些列的文件，旧的官方格式文件不算覆盖（离线读报缺）。
- 视图只做整数运算与改名：`date` = 整数 date 列转 Date，`minute` = ms_of_day × 10⁶ 转 Time，`expiration` 同 date；strike / bid / ask / close 是原始列，调用方在视图上按它们过滤会下推到读文件。
- 价格用原生值，不还原官方尾差。"没有价格"原样是 0：报价里买卖两侧同时为 0（QQQ 2024-03 1764 万行中 4.5 万行，只有一侧为 0 的一行也没有），只出现在合约当天第一笔有效报价之前。**有效报价 = ask > 0**；真实的 0 买价（深度虚值，同月 321 万行）ask > 0，不受影响。
- `tdxclient.Client` 不再有 `official` 模式，期权数据端点原样返回；列表端点与参考资料（日历、利率）照旧转成 `data/extra/ref/` 现有文件的列。
- IB3 的读取层（`IB3/scripts/engine/options.py`）同样只认原生格式、同样口径，由 IB3 自己实现（IB3 与 IB2 隔离）。

## Alternatives considered

- **视图里把"没有价格"转成 NaN（保持过渡期的值）**：下游结果与改前完全一致，bitcheck 零差异。否掉：NaN 在 polars 比较里为真（`NaN > 0`、`NaN >= NaN`），现有的"有效报价"过滤挡不住，靠的是这些行恰好在当天首笔报价之前；还要保留按 size / exchange / condition 判定的经验规则。
- **转成 null**：语义最准，polars 的比较与过滤会自动丢 null。否掉：下游按 NaN / 0 写的判断要逐处排查，收益不如统一"ask > 0"一条规则。
- **保留尾差还原**：bitcheck 能逐位相同。否掉：视图要永远模仿已不用的官方 SDK 解码，且挡住 strike 过滤下推；差异只有 1 ULP（SPXW 行权价 9e-13）。
- **继续兼容两种格式**：万一旧文件从别处回来也能读。否掉：bucket 与本机已核对全是原生格式（DOWNLOAD.md 二），旧格式文件现在会被 `_is_raw` 拒掉、离线读取报缺，不会静默读错。

## Consequences

- 收益：视图从两支变一支，删掉时区换算、尾差还原、NaN 还原、格式分段与迁移脚本；按腿读一天 25.1 → 6.9 ms，整天 25.4 → 19.2 ms，月快照 346 → 281 ms，SPXW 一年 EOD 83.7 → 70.3 ms（PERFORMANCE.md 三·第八轮）。
- 代价：视图输出与改前不逐位相同：价格差 ≤ 1 ULP；"没有价格"的行 NaN → 0（QQQ 一天 2,238 行）。分钟快照里这类行被 ask > 0 滤掉（QQQ 2024-03 快照与改前逐值相同）；不经快照、自己读视图算价格的代码必须先按 ask > 0 过滤。
- 代价：旧的官方格式文件不能再读；以前用官方格式跑出的派生缓存按内容指纹失效重建（原始文件早在 B5 转换时已变）。
- 验证：`IB2/test` 135 项、`IB2/scripts/tests` 122 项、`sellput` 26 项通过；`temp/c3/compare.py` 逐值比 6 种读法；`market.py` 的 `SNAP_VERSION` / `EOD_VERSION` / `LEGS_VERSION` 各加 1，派生缓存按新视图重建后跑代表档 bitcheck（IWMWG60、VS15、SOXLF、QQQW × FULL / OOS / $1M，对 f3b3635）：36 张表形状与全部非浮点列（笔数、日期、合约、张数）相同，浮点列最大相对差 1.8e-15（`open_net` −0.33 对 −0.32999999999999996 这类），没有一笔成交因"没有价格"改成 0 而变化。

相关：[原始文件改存原生格式](2026-11-30-thetadata-native-raw-format.md)（过渡期双格式视图，本篇取代其中视图分派与还原的部分）、[换成 thetadatadx](../process/2026-11-30-thetadata-client-thetadatadx.md)（`to_official` 还原规则的来历）。
