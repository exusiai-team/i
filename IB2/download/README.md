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
- 确认无数据的月份放 `.nodata` 标记：较晚上市的 COIN、HOOD、IBIT、PLTR、SOFI、TSLL 从上市后才有数据；期权三类里 LLY、MARA、META、SMCI 的 2020-01、02 也是 `.nodata`。
- NBBO 里因 ThetaData 服务端数据损坏而跳过的少量（日期、到期日、单边、行权价）列在同目录的 `.gaps.json`，其余完整。
- **整天缺失（ThetaData 服务端，2026-12-03 全景核查）**：下列交易日服务端现在对这些标的的全部端点（EOD、1 分钟报价、trade_quote、Greeks）都回
  "No data found"，官方 SDK 与 thetadatadx 一样；同日别的标的正常，11 月前下的旧文件里有（服务端回退，不是休市）。
  月文件照常存在、只少这一天，没有 `.gaps.json` 记录（thetadl 把无数据当空日）。待补清单是
  `sellput/explore/theta_standard/repair_targets.json`（53 条：2019-08-28 的 45 个文件，加 2022 年 QQQ 1 秒报价 8 天），服务端恢复后跑
  `gh workflow run theta-queue.yml -f only=REPAIR` 补回；bucket 上的动态清单 `_meta/repair/remaining.json` 每轮开跑前按远端文件尾自动剔已补的。
  - 2019-08-28（45 个文件，仍缺）：1 分钟报价 QQQ SPY SPX SPXW RUT RUTW NDX NDXP 与个股 / ETF 23 只；trade_quote 11 只；Greeks QQQ SPY SPXW。
    同期 EOD 也缺 2019-08-26 / 27 / 28 / 30 的多只标的。2026-12-09 复核：v3 的 1 分钟、1 秒、逐笔、EOD、OI、Greeks（两个模型 ×
    latest/1）与 symbol 通配、at-time、extended hours，PROD 与 STAGE 都试过，同一请求重试 8 次仍全回无数据。
  - 2022-10-21（46 个文件）：1 分钟报价 QQQ SPY IWM GLD XLF NDX NDXP XND 与个股 16 只；trade_quote 22 只（含 QQQ、SPXW、SPY）；
    EOD 缺 DELL LRCX PANW TSM XND。**已补**：云端 2026-12-08 重传月文件、本机 12-09 换入；2026-12-09 逐条复核，46 个目标服务端都回数据。
  - 2024-06-21：1 分钟报价 LRCX、NDX、PANW 3 个文件（同日另 25 个已于 2026-12-03 重下补齐）。**已补**：2026-12-09 复核，
    三个月文件的远端文件尾已含这一天；服务端对这天时有时无（同一条请求重试 8 次命中 5–6 次），补数时要重试。
  - QQQ 1 秒报价（`option_quoteb_1s` b5_n3，2026-12-10 本机全段核查，仍缺）：2022-07-28、07-29、08-01、08-03、08-04、08-05、08-08、
    10-21 整天无行，同日 1 分钟报价与 K 线都有；07 / 08 两月的 `.gaps.json` 对这 7 天各记约 100 条服务端报错（Corrupt FIT data /
    Wrong number of data fields）。8 条已加进 `repair_targets.json` 与 bucket 的 `_meta/repair/remaining.json`（一天一条）。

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
