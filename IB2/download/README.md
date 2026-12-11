# download/：下载哪些数据

下载代码都在本目录，数据落在 `IB2/data/extra/`，与 HF bucket `silverwolf-x/i` 的 `extra/` 逐路径一致。布局和读写规则见 `IB2/AGENTS.md` 八。

原则：dte 是距到期日的上限，大的包含小的，所以每类只存最大的一档（超集），更小的 dte 由 `thetadl.load_range` 在内存里过滤。只存整月，当月不下：整月要等美东日期过了月末最后一天，月末落在周末时（如 2026-10-31 周六）当天就算走完，不用等到下月 1 日；EOD、OI 请求时终点收到美东昨天。

EOD、OI、富途 K 线一个标的一年一个文件（`<规格>_YYYYMM-YYYYMM`）：下载器按月下载，写完自动并进该年的文件，当年每月重写一次；1 分钟报价仍是一个月一个文件。

## HF bucket 上的数据

按 2026-10-31 的 bucket 清单核对。

| 数据 | 标的 | dte | 期间 | 备注 |
|---|---|---|---|---|
| 期权 EOD | 全部 66 只 | dte120 | 2020-01 → 2026-09 | call+put；`thetadl.py option-eod` |
| 持仓量 OI | 全部 66 只 | dte120 | 2020-01 → 2026-09 | 06:30 ET 发布，反映前一交易日；`thetadl.py option-oi` |
| 1 分钟 NBBO 全天 | 指数 5 只 | dte45 | 2020-01 → 2026-09 | 时段 09:30–16:15；`thetadl.py option-quote` |
| 1 分钟 NBBO 全天 | 其余股票与 ETF | dte10 | 2020-01 → 2026-09 | 时段 09:30–16:00；`thetadl.py option-quote` |
| 1 分钟 K 线 | ETF + 个股，60 只（不含 FB） | — | 2020-01 → 2026-09 | 富途，含盘前盘后、不复权；`futudata.py ohlc-1m` |
| 日线 | ETF + 个股 60 只，加 10 个指数 | — | 全历史 | yfinance，唯一的日线来源；`yfdata.py` |
| 利率 | SOFR 与国债 M1–Y30，共 12 个 | — | 2024-01 起 | FREE 利率订阅只给到 2024 起；`thetaref.py --rates` |
| 交易日历 | — | — | 2020 → 2026 | 休市与半日市；`thetaref.py --calendar` |
| 到期日清单 | 全部 66 只 | — | 全部 | `thetaref.py --expirations` |

全部 66 只：
- 指数（5）：RUT、RUTW、SPX、SPXW、VIX
- ETF（25）：ARKK、EEM、EWZ、FXI、GDX、GLD、HYG、IBIT、IWM、KRE、QQQ、SLV、SMH、SOXL、SOXX、SPY、SQQQ、TLT、TQQQ、TSLL、USO、UVXY、XBI、XLE、XLF
- 个股（36）：AAPL、AMD、AMZN、AVGO、BA、BABA、BAC、COIN、FB、GME、GOOGL、HOOD、INTC、JPM、LLY、MARA、META、MRNA、MSFT、MSTR、MU、NFLX、NIO、NKE、NVDA、ORCL、PFE、PLTR、PYPL、SMCI、SNAP、SOFI、TSLA、UNH、WMT、XOM

日线另有 10 个指数：^GSPC、^IRX、^NDX、^RUT、^SKEW、^VIX、^VIX3M、^VIX6M、^VIX9D、^VVIX（文件名里 `^` 换成 `_`）。

## 例外

- FB 是 META 2022-06 改名前的代码：EOD、OI 到 2022-06，NBBO 到 2021-06，与 META 互补；没有 K 线和日线。
- 确认无数据的月份放 `.nodata` 标记：较晚上市的 COIN、HOOD、IBIT、PLTR、SOFI、TSLL 从上市后才有数据；期权三类里 LLY、MARA、META、SMCI 的 2020-01、02 也是 `.nodata`（LLY、MARA 这两个月 2026-12-10 核查发现逐笔有成交，按真缺进了补数清单，见下）。
- NBBO 里因 ThetaData 服务端数据损坏而跳过的少量（日期、到期日、单边、行权价）列在同目录的 `.gaps.json`，其余完整。
- **整天缺失（2026-12-10 全 bucket 逐日核查）**：纯云端读了 22,943 个盘中与 EOD / OI 文件的逐日日期（文件尾元数据 + 跨天行组的 date 列，
  脚本与步骤见 `sellput/explore/theta_standard/audit/`），对照 XNYS 交易日，在每个（数据集，标的）有数据的首末日之间找缺的交易日，共 9,686 个（文件，日）。逐条归因后：
  - **不是缺失（9,024 个）**：dte 有上限的文件当天窗口内没有到期日，或周度合约当天还没挂牌（按同日 EOD 已挂牌的最近到期日判）；
    逐笔当天全链成交量为 0（EOD）；反向拆股、分拆当天及之后 5 个交易日（期权改成调整后代码，如 UVXY1，原代码查不到；拆股日来自 yfinance）；
    SMCI 2018-08 被摘牌到 2020 年重新上市之间。
  - **疑似公司行为、不进补数清单（15 个）**：BABA 2024-06-13、2025-06-12，GME 2025-10-03，TSLL 2025-12-10，都是当天各数据集全缺、次日 OI 缺，与拆股日一样的形态。
  - **真缺，进补数清单（647 条，一天一条）**：`sellput/explore/theta_standard/repair_targets.json`，bucket 动态清单 `_meta/repair/remaining.json`，
    theta-repair 每轮探测、有数据就补。EOD / OI 年文件按日插回（`repair.splice_one`）。
    - 2019-08-26 → 30：242 条。08-28 全市场；08-27、08-30 是 S 到 X 开头的约 20 只；08-26 只有 LLY、LRCX、MARA。
    - LLY、MARA 2019-09 → 2020-03：197 条（EOD / OI 为主；同期逐笔有成交，可见不是没交易）。
    - LLY、LRCX 2022-06-16 → 08-17：120 条（EOD、OI、1 分钟报价，逐笔有）。
    - 2022-10-21：27 条（13 只的 1 秒现价带，DELL、LRCX、NDX、NDXP、PANW、TSM、XND 的 EOD / OI）。
    - QQQ 1 秒 2022-08-01 → 08-08 共 5 天（07-28、07-29 已于 2026-12-10 由 theta-repair 补回），AAPL 2019-10-24、25 各 5 个数据集，
      AMD 1 秒 2016-04-29，MARA OI 2016-09-20 → 11-16，IWM、JPM、KRE OI 2019-02-06。
  - 已补回的：2022-10-21 的 1 分钟报价与逐笔 46 个文件（2026-12-08 云端重下），2024-06-21 的 28 个文件（12-03 / 12-09），
    QQQ 1 秒 2022-07-28、07-29（12-10 theta-repair）。服务端对缺日时有时无（同一请求重试 8 次命中 5–6 次），所以补数靠每轮重探。
  - 2019-08-28 在 2026-12-09 用官方 SDK、官方终端 REST、at-time、IV 等路径复核仍全回无数据，官方日期索引却列出这一天，可交供应商的复现见 #10。
  - 原清单里 ARKK、ASML、DELL、MARA、MRNA、MSTR、SOXX、SQQQ 的 2019-08-28 dte10 1 分钟报价是合法空日（2026-12-09 已核实），已移出。
  - **部分缺失（某天只缺部分合约），逐合约补（2026-12-10 起）**：`.gaps.json` 共 2,378 条（266 个文件：1 秒现价带 2,214，1 分钟报价 162，Greeks 2），
    加上行数不到当月中位 15% 的 TQQQ 2020-10-12、SPXW 2020-09-22 两天（FB 2016-04-29 的 13 条已在 `.gaps.json` 里），进 bucket 清单 `_meta/repair/gaps.json`。
    theta-repair 每轮先补整天（预算六成），剩下的时间按试过次数从少到多逐个请求那个（到期日，单边，行权价）；拿到了才拉回文件，
    按下载时的串接顺序插回原位（`repair.gapfix_file`：现价带按到期日、行权价；1 分钟与 Greeks 按到期日、put 先 call 后、行权价），
    核对原有行逐值不变、其它天行数不变，再覆盖上传并从 `.gaps.json` 去掉补上的那几条；文件里已有的（清单过期）不重复插。
    行数异常少的两天按 `_band_contracts` 重算当天应有的合约，只请求文件里没有的。

## 不在 bucket 上

| 数据 | 脚本 | 说明 |
|---|---|---|
| 某一时点的最后 NBBO（`option_at`） | `thetadl.py option-at-time` | 按需下载 |
| 财报事件期权 EOD（`option_events`） | `earn.py` | 事件表在 `sellput/explore/earn/_events.parquet` |
| IB 历史 bar（`ib_<bar>`） | `ibdata.py` | 放 `data/local/`，只留本机 |

## 常用命令

在 `IB2/` 目录运行，`--plan` 只列计划、不联网：

```
python download/thetadl.py option-eod SPXW:120 IWM:120 --tier value
python download/thetadl.py option-oi SPY:120 --tier value
python download/thetadl.py option-quote SPY:10 --tier value --newest-first
python download/thetaref.py --rates --calendar --expirations SPY SPXW
python download/futudata.py ohlc-1m [SYM ...] --through 2026-09   # 本机开 OpenD；额度 100 只 / 7 天
python download/yfdata.py SOXL ^VIX
python download/earn.py
python download/hive.py audit
python download/hive.py compact      # 月文件并成年文件（迁移旧布局用；下载器写完会自己并）
uvx hf buckets sync data/extra hf://buckets/silverwolf-x/i/extra --exclude .thetadl.lock   # 按文件夹同步，不逐文件上传；先 --dry-run；上传由用户决定
```
