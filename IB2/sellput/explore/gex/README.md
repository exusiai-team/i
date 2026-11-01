# gex/：gamma wall / GEX 能否改进 IWMWG60（#121 第4轮）

结论在 [IWM.md 7.5](../../../IWM.md)。全部只用真实持仓量（`option_oi`）、EOD 与 1 分钟报价、IWM 1 分钟 K 线；中间结果在 `out/`（不入库）。

在 `IB2/` 下按顺序运行（`uv run python -B sellput/explore/gex/<脚本>`）：

| 顺序 | 脚本 | 做什么 | 依赖 |
|---|---|---|---|
| 1 | `build.py IWM SPY SPXW SPX` | 逐日链表：当天 OI × 前一日 IV（≤ 45 天）→ `chain_<SYM>` | — |
| 1' | `GEX_DTE=120 build.py IWM` | 同上，≤ 120 天 → `chain120_IWM` | — |
| 2 | `levels.py` | H2 墙是否盘中支撑 / 阻力（触价事件 vs 其它行权价）；共用 `gam` / `load_bars` / `ols_cluster` | 1 |
| 3 | `regime.py` | H1 大盘（SPY / SPX）与 IWM 净 GEX 分档 → 盘中回归 / 延续 | 1 |
| 4 | `hold.py` | H4 put 墙是否持有期支撑（周二破位率，日固定效应 + 距离分档） | 1 |
| 5 | `futu.py` | H5 富途课程三步法（flip、正 / 负 gamma 区的墙、择时、持有期）→ `futu_fri` | 1' |
| 6 | `futu_tail.py` | H5-D 负 gamma 尾部控制 RV / 动量 / VIX、分段 | 5 |
| 7 | `wsk.py` | 旧留观"13:30 压在 put 墙上就不开"在 2021-10 → 2024-04 新样本上检验 | 1 |
| 8 | `friday.py` → `friday_eval.py` | H7 只用周五当天的期权（盘中 IV，当天 / 周二到期分开）：墙、午后波动、周末释放、择时、限价成交、几点卖 | 1 |
| 9 | `raw.py` | H8 不带假设的 14 个原始持仓特征 → 结果秩相关、控制权利金厚度、PCH 标记 → `raw` / `pch_fri` | 1, 5, 8 |
| 10 | `proxy.py` | 大亏偏负 gamma 的二项检验；不用期权数据的代理标记 → `proxy_fri` | 5 |
| 11 | `flip45.py` | flip 改用 ≤ 45 天链（定义扰动）→ `futu_fri45` | 1, 5 |
| 12 | `engine.py <变体>` | H6 / H8 变体经 `IB2/scripts` 引擎回测（每个变体一个进程；`BASE=FB`、`MKT=1`、`GEXTAB=45`） | 5, 9, 10, 11 |
| 13 | `engine_report.py` | 变体指标、硬规矩与换回 10 天、UNI / RND / 代理 / 定义扰动对照 | 12 |
| — | `sign.py`、`pin_exp.py` | 符号惯例的 EOD 粗核；到期日钉价 vs 对称点 | 1 |

`engine.py` 要跑的变体：`BASE0 GXN GXP PWB PWBP PDPCH`（基档 × 限价 / 市价）、`UNI RND1…20 PXMOM PXHI PXLV PXABV RD1…20`（限价）、`GEXTAB=45 … GXP`。
