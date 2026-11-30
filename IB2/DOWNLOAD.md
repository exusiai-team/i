# ThetaData 下载清单

ThetaData 期权订阅期内要下的全部数据、下载队列、每日检查与退订，以及原始格式迁移。本文件是清单的唯一正本；进度与讨论写在 issue #10 的评论里。研究侧用途在 `IB3/PLAN.md`「ThetaData 采购备忘」，现有数据资料表见 #113，下载器用法见 `download/thetadl.py` 文件头。

订阅：2026-11-30 起期权 Standard（账户实测 `options_subscription = 2`；2016-01 起、tick 级、4 并发），股票 Free（`stock_subscription = 0`）。续费日：待填。
客户端：`download/tdxclient.py`（thetadatadx，2026-11-30 起，见[决策笔记](../.agents/notes/implemented/process/2026-11-30-thetadata-client-thetadatadx.md)）。同一账户只能有一个会话：下载期间不开别的客户端。

## 一、总目标（Standard 订阅月后的期权数据）

原则同 #113：dte 是距到期日的上限，较大的 dte 包含较小的；时段长的包含短的。每个（数据集，标的）只保留一个超集规格，更小的子集由 `load_range` 在内存过滤。

| 数据 | 标的 | 规格 | 期间 | 本月新增 | 备注 |
|---|---|---|---|---|---|
| 期权 EOD | 全部 79 只（原 66 + NDX 类 3 + 新增 10） | dte120 | 2016-01 → 2026-10 | 2016–19；新标的全段 | 超集，含 dte45 / 50 / 60；~1 GB |
| 持仓量 OI | 同上 | dte120 | 2016-01 → 2026-10 | 同上 | 超集，含 dte50；06:30 ET 发布、反映前一交易日 |
| 1 分钟 NBBO 全天 | 指数 5 只：SPX、SPXW、RUT、RUTW、VIX | dte45，09:30–16:15 | 2016-01 → 2026-10 | 2016–19 | 超集，含 dte10；SPXW 2016–19 约 6 GB |
| 1 分钟 NBBO 全天 | NDX 类 3 只：NDX、NDXP、XND | dte45，09:30–16:15 | 有数据起 → 2026-10（NDXP 2018-02、XND 2021-05） | 全段（新标的） | 只当信号源；未实测，估 10–20 GB |
| 1 分钟 NBBO 全天 | QQQ、SPY | **dte45，09:30–16:15** | 2016-01 → 2026-10 | 全段重下 | 超集，覆盖现有 `0930-1600_dte10`；含 16:00–16:15（D3）；~21 GB |
| 1 分钟 NBBO 全天 | 其余股票与 ETF（59 只） | dte10，09:30–16:00 | 2016-01 → 2026-10 | 2016–19 | SOXL 为 dte30；~25 GB |
| 1 分钟 NBBO 全天 + EOD / OI | 新增 10 只：DELL、AMAT、TSM、ARM、ASML、LRCX、CRWD、COST、APP、PANW | dte10，09:30–16:00；EOD / OI dte120 | 2016-01（或上市起）→ 2026-10 | 全段（新标的） | AI / 半导体链与 NDX 大权重缺口（见三）；~10 GB |
| 1 分钟 Greeks 一阶 + IV | QQQ、SPY、IWM、SPXW | 同该标的的 NBBO 规格 | 2016-01 → 2019-12 | 全部（新数据集） | **带 `underlying_price`**：2016–19 每分钟现价的唯一来源；~6 GB |
| 逐笔成交 + 当时 NBBO（trade_quote） | QQQ、SPY、IWM、SPXW | dte10，09:30–16:15 | 2016-01 → 2026-10 | 全部（新数据集） | 期权异动、主动买卖、流量版 GEX；1 分钟 OHLC 由它聚合；~30 GB |
| 逐笔成交 + 当时 NBBO（trade_quote） | A 档 12 只：NVDA、MSFT、META、AVGO、AAPL、AMZN、GOOGL、TSLA、AMD、SMH、TQQQ、NDXP | dte10，09:30–16:00（NDXP 16:15） | 2016-01（或上市起）→ 2026-10 | 全部（新数据集） | 龙头期权流对 QQQ 的领先；~40 GB / ~20 h（按 QQQ 每日 3–7 s 推，未实测） |
| 1 秒 NBBO 全链 | **QQQ** | dte10 全部行权价，09:30–16:15 | 2022-11-15 → 2026-10 | 全部（新数据集） | 交易载体：任意合约任意秒的对手价；每天 ~977 个"行权价·到期"请求；~190 GB / ~105 h |
| 1 秒 NBBO 现价带 | SPXW | 最近两个到期、现价 ±5%（每天 ~210 个行权价） | 2022-11-15 → 2026-10 | 全部（新数据集） | 交易载体；全链 dte45 要 ~550 h，下不完；~60 GB / ~23 h |
| 1 秒 NBBO 现价带 | A 档 13 只：SPY、IWM、NVDA、MSFT、META、AVGO、AAPL、AMZN、GOOGL、TSLA、AMD、SMH、TQQQ | 最近两个到期、现价 ±3% | 2022-11-15 → 2026-10 | 全部（新数据集） | QQQ 的主要方向来源：秒级领先滞后、同时快市的价差；每天合计 ~254 个行权价；~71 GB / ~28 h |
| 1 秒 NBBO 现价带 | B 档 3 只：TLT、GLD、IBIT | 同上 | 同上 | 全部（新数据集） | 跨资产冲击的秒级传导；~14 GB / ~6 h |
| 1 秒 NBBO 现价带 | NDXP | 同上（行权价密，每天个数未测） | 2022-11-15 → 2026-10 | 全部（新数据集） | 先下一周量一下；估 ~30 GB / ~25 h |
| 1 秒 NBBO 现价带 | QQQ、SPY、SPXW | 最近两个到期、现价 ±3% | 2016-01 → 2022-11-14 | 全部（新数据集） | 第二留出段与旧制度也能按同一成本口径检验；~80 GB / ~47 h |
| tick NBBO | QQQ、SPXW | 同 1 秒，但从 09:29 起请求 | 抽 20 天 | 全部（新数据集） | 1 秒、1 分钟的超集（本地可逐值推出，见四）；看秒内跳价对成本的影响；~11 GB |

本月新增合计约 **620 GB**，4 并发约 **310 h ≈ 13 天**（按实测外推；留 1.5 倍余量也在 20 天内，一个月 4 槽约 720 h）。磁盘不作约束（用户 2026-11-30）。

1 秒的估算口径：每个"行权价·日"一个请求（call+put），~1.6 s，4 并发；每合约日 0.14 MB（QQQ ATM 实测，远月 / 深虚值和个股应更小，未实测）；行权价个数取本地 2024 年 EOD 每天最近两个到期、现价 ±3% 的中位：SPXW 126、SPY 64、QQQ 58、IWM 26、AVGO 22、META 21、MSFT 20、NVDA 18、TQQQ 13、AAPL / AMZN / GOOGL / TSLA / AMD / SMH 各 10、GLD 23、TLT 16、IBIT 12。

1 秒不下的：SPX（AM 结算月度，SPXW 覆盖）、RUTW（IWM 覆盖）、NFLX、MSTR、COIN、MU、PLTR、SOXL、SLV（个股事件为主，和 QQQ 日内方向关系弱）、新增 10 只（先看 1 分钟有没有用）；SPXW 全链（~550 h）。

全部 79 只：
- 指数（5）：RUT、RUTW、SPX、SPXW、VIX
- NDX 类（3，本月新增）：NDX、NDXP、XND
- ETF（25）：ARKK、EEM、EWZ、FXI、GDX、GLD、HYG、IBIT、IWM、KRE、QQQ、SLV、SMH、SOXL、SOXX、SPY、SQQQ、TLT、TQQQ、TSLL、USO、UVXY、XBI、XLE、XLF
- 个股（46）：AAPL、AMD、AMZN、AVGO、BA、BABA、BAC、COIN、FB、GME、GOOGL、HOOD、INTC、JPM、LLY、MARA、META、MRNA、MSFT、MSTR、MU、NFLX、NIO、NKE、NVDA、ORCL、PFE、PLTR、PYPL、SMCI、SNAP、SOFI、TSLA、UNH、WMT、XOM；本月新增 10 只：AMAT、APP、ARM、ASML、COST、CRWD、DELL、LRCX、PANW、TSM

## 二、分工与原始格式迁移（2026-11-30 定）

目标：hive 里的原始文件改存 thetadatadx 原生格式（`date` + `ms_of_day`、整数 `expiration`、`C` / `P`、Int32、无浮点尾差、"没有价格"为 0），删掉 `tdxclient.to_official` 转换层；读取只经各自的视图（IB2 是 `thetadl.load_range` / `load_cached`，IB3 自己一层），原始格式以后再变只改视图。

用户定（2026-11-30）：已有文件**原地改写**，IB3 的 28 个直接读原始文件的冻结脚本（`research/runs/` 27 个、`live/verify.py`）此后不再能运行，以前的册结果不能复现；下载等"下载存原生格式"（A1）做完再开；**IB3 与 IB2 保持隔离**，IB3 自己写读取层；**下载放在另一台本地电脑，下完直接同步 HF bucket**。

三条线互不阻塞，只有标"依赖"的地方要等：

| 线 | 在哪做 | 任务 | 依赖 | 状态 |
|---|---|---|---|---|
| **A 下载器代码** | 本机，合进 main 后下载机拉取 | A1 下载存原生格式：`tdxclient` 不再转回官方格式；`thetadl` 自己读已有文件的地方（覆盖判断、超集复用、`hive.compact`、视图）按文件 schema 两种都认；IB2 代表档 bitcheck（读旧文件结果不变） | PR #125 | 完成（4 个整月原生重下，视图与旧文件逐值相同；bitcheck 36 表相同） |
| | | A2 新端点 `option-greeks1`、`option-trade-quote`（一天一请求、按月成文件），`hive.LAYOUT` 加数据集 | A1 | 完成（QQQ 2024-06 trade_quote 与官方 SDK 同一请求逐位相同；2016-03 greeks1 带标的价） |
| | | A3 逐行权价下载器 `option-quote-band`（1 秒 / tick；`--band` 现价带 %、`--nexp` 最近 N 个到期，不给就是全链）→ 数据集 `option_quoteb_<iv>` | A1 | 完成（QQQ 2024-06 1 秒 ±3% 最近 2 个到期：5,361 万行、314 MB、557 s，每天 108–128 个合约；抽 3 个合约与官方格式单独请求逐值相同） |
| **B 下载** | 另一台本地电脑 | 按下面「下载优先级」跑；每完成一档按文件夹 `hf buckets sync` 上传。它是 bucket 里 ThetaData 数据**唯一的写入方** | 各档注明 | 待开 |
| **C 本机数据与读取** | 本机 | C1 IB3 读取层：`IB3/scripts/engine/options.py` 作 IB3 唯一的期权数据入口，两种格式都认；`research/gex.py` 改走它；冻结的 28 个不动。测完在 IB3 提交一次，不推送 | 无 | 待做 |
| | | C2 本机数据换成原生格式：不在本机转换，等 B5 在下载机上把旧数据转成原生格式、传进 bucket，从 bucket 同步下来覆盖 | B5 | 待做 |
| | | C3 收尾：IB2、IB3 视图删掉旧格式分支，`to_official` 只留列表端点的小转换，更新 #113 资料表 | C2 | 待做 |

- 旧数据由**下载机**本地转换、不在本机转、也不重下：bucket 只有下载机一个写入方，本机只从 bucket 同步；转换无损（官方格式与原生格式互逆，`convert.py` 每个文件转回核对），2026-11-30 本机核对 4 个整月，转换结果与 thetadatadx 实际下载的原生文件逐值相同、行序相同。
- 同一账户只能有一个会话：下载机跑着时，本机不能登录 ThetaData（探针、`thetaref`、联网测试都要等它停）。

### 下载优先级（B 线）

排序原则：① 只有 Standard 才拿得到、对 IB3 最有用的先下（订阅到期就没了）；② 只等 A1 就能下的先排上，让下载机在 A2 / A3 写代码期间不空转；③ 2020–26 已有数据不重下，改成本地转换（B5），不占 API。

| 档 | 内容 | 依赖 | 估时 |
|---|---|---|---|
| B0 | 2016–19 第二留出段核心：QQQ、SPY、IWM 1 分钟 dte10、SPXW、VIX 1 分钟 dte45 0930-1615、这 5 只的 EOD / OI dte120 → QQQ、SPY 1 分钟 dte45 0930-1615 全段（2016 → 2026-10，含 D3 的 16:00–16:15） | A1 | ~1 天 |
| B1 | trade_quote QQQ、SPY、IWM、SPXW dte10，先 2022-11 → 2026-10、再 2016 → 2022-10；Greeks 一阶 1 分钟 QQQ、SPY、IWM、SPXW 2016–19 | A2 | ~10 h |
| B2 | 1 秒 QQQ、SPXW 现价带 2022-11 → 2026-10（成本校准）；tick 抽 20 天 | A3 | ~20 h |
| B3 | 其余 2016–19：61 只的 1 分钟 + EOD / OI；NDX 类 3 只；新增 10 只（全段） | A1 | ~1.5 天 |
| B4 | 1 秒 A 档 13 只现价带；trade_quote A 档 12 只；NDXP 1 秒（先一周量）；1 秒 QQQ 全链 2022-11 →；1 秒 QQQ / SPY / SPXW 2016 → 2022-10 回补；1 秒 B 档 | A2、A3 | ~9 天 |
| B5 | 已有 2020–26 数据转成原生格式：**不重下**，下载机从 bucket 拉旧文件，`python download/convert.py` 就地转换（逐文件转回官方格式逐值核对，不过就不替换），再同步回 bucket。不占 API，可与 B0–B4 并行 | 无 | 约几小时（本机实测 QQQ 1 分钟一个月 1,764 万行 5.7 s） |

吞吐不够时从后往前砍：B4 的 1 秒 B 档 → 1 秒回补只留 QQQ → 1 秒 QQQ 全链只留 2024 起 → NDXP 1 秒 → trade_quote A 档只留 2022-11 起。B0–B2 不砍。

### 下载机命令（B 线）

在下载机的 `IB2/` 下运行（拉 main，`IB2/.env` 放 `THETADATA_API_KEY`，`pip install thetadatadx-py`）。每条命令前加 `--plan` 可先看块数与估算；同一时间只跑一条；每条都放后台、输出进日志、末尾写 `EXIT_CODE`。整月才下，当月下不了；已下的块自动跳过，中断后重跑同一条命令即续传。

```
T="--tier standard"; A="--start 2016-01-01 --end 2019-12-31"; W="--window 0930-1615"
# B0
python download/thetadl.py option-quote IWM:10 $T $A
python download/thetadl.py option-quote SPXW:45 VIX:45 $W $T $A
python download/thetadl.py option-eod QQQ:120 SPY:120 IWM:120 SPXW:120 VIX:120 $T $A
python download/thetadl.py option-oi  QQQ:120 SPY:120 IWM:120 SPXW:120 VIX:120 $T $A
python download/thetadl.py option-quote QQQ:45 SPY:45 $W $T --start 2016-01-01 --newest-first
# B1
python download/thetadl.py option-trade-quote QQQ:10 SPY:10 IWM:10 SPXW:10 $W $T --start 2022-11-01 --newest-first
python download/thetadl.py option-trade-quote QQQ:10 SPY:10 IWM:10 SPXW:10 $W $T --start 2016-01-01 --end 2022-10-31
python download/thetadl.py option-greeks1 QQQ:45 SPY:45 $W $T $A
python download/thetadl.py option-greeks1 IWM:10 $T $A
python download/thetadl.py option-greeks1 SPXW:45 $W $T $A
# B2（1 秒现价带；tick 抽一整月约 20 个交易日）
python download/thetadl.py option-quote-band QQQ:10  --interval 1s $W --band 3 --nexp 2 $T --start 2022-11-01 --newest-first
python download/thetadl.py option-quote-band SPXW:10 --interval 1s $W --band 5 --nexp 2 $T --start 2022-11-01 --newest-first
python download/thetadl.py option-quote-band QQQ:10 SPXW:10 --interval tick --window 0929-1615 --band 3 --nexp 2 $T --start 2024-06-01 --end 2024-06-30
# B3（61 只 = 总目标里除 QQQ、SPY、IWM、SPXW、VIX 外的原 66 只；新增 10 只与 NDX 类全段）
python download/thetadl.py option-quote <个股 / ETF 各 :10，SOXL:30> $T $A
python download/thetadl.py option-quote SPX:45 RUT:45 RUTW:45 $W $T $A
python download/thetadl.py option-eod <61 只各 :120> $T $A;  python download/thetadl.py option-oi <同上> $T $A
python download/thetadl.py option-quote NDX:45 NDXP:45 XND:45 $W $T --start 2016-01-01
python download/thetadl.py option-eod NDX:120 NDXP:120 XND:120 $T --start 2016-01-01;  python download/thetadl.py option-oi <同上> $T --start 2016-01-01
python download/thetadl.py option-quote DELL:10 AMAT:10 TSM:10 ARM:10 ASML:10 LRCX:10 CRWD:10 COST:10 APP:10 PANW:10 $T --start 2016-01-01
python download/thetadl.py option-eod <这 10 只各 :120> $T --start 2016-01-01;  python download/thetadl.py option-oi <同上> $T --start 2016-01-01
# B4
python download/thetadl.py option-quote-band SPY:10 IWM:10 NVDA:10 MSFT:10 META:10 AVGO:10 AAPL:10 AMZN:10 GOOGL:10 TSLA:10 AMD:10 SMH:10 TQQQ:10 --interval 1s $W --band 3 --nexp 2 $T --start 2022-11-01 --newest-first
python download/thetadl.py option-trade-quote NVDA:10 MSFT:10 META:10 AVGO:10 AAPL:10 AMZN:10 GOOGL:10 TSLA:10 AMD:10 SMH:10 TQQQ:10 NDXP:10 $W $T --start 2016-01-01 --newest-first
python download/thetadl.py option-quote-band NDXP:10 --interval 1s $W --band 3 --nexp 2 $T --start 2026-10-01 --end 2026-10-31   # 先量一个月
python download/thetadl.py option-quote-band QQQ:10 --interval 1s $W $T --start 2022-11-01 --newest-first          # 全链
python download/thetadl.py option-quote-band QQQ:10 SPY:10 --interval 1s $W --band 3 --nexp 2 $T --start 2016-01-01 --end 2022-10-31
python download/thetadl.py option-quote-band SPXW:10 --interval 1s $W --band 3 --nexp 2 $T --start 2016-01-01 --end 2022-10-31
python download/thetadl.py option-quote-band TLT:10 GLD:10 IBIT:10 --interval 1s $W --band 3 --nexp 2 $T --start 2022-11-01
# B5（不联网，可与上面并行）：拉旧文件 → 就地转换 → 同步回去
uvx hf buckets sync hf://buckets/silverwolf-x/i/extra data/extra --exclude .thetadl.lock --exclude "**/*.parts/**"   # 拉；先 --dry-run
python download/convert.py --plan
python download/convert.py --workers 4
# 每档下完、转完同步（只增不删；同名文件覆盖 bucket 里的官方格式旧文件，即"原地改写"）：
uvx hf buckets sync data/extra hf://buckets/silverwolf-x/i/extra --exclude .thetadl.lock --exclude "**/*.parts/**"
```

## 三、新增标的（2026-11-30 定：NDX 类与"加"的两组已并入总目标）

按 dte ≤ 45 期权日成交权利金额排（`temp/ib3dl/probe_roots.py`：2026-10-15 一天排 153 只，候选再取 2026-09-03 / 09-16 / 09-29 / 10-07 / 10-22 五天中位）。对照：QQQ 中位 12.3 亿美元/天，本地已有的 MSFT、LLY、BA 量级是 1.5–0.5 亿。

| 组 | 标的（五天中位，百万美元） | 为什么 | 结论 |
|---|---|---|---|
| NDX 类 | NDXP 304、NDX 42 | NDXP 在 10-15 那天 153 只里排第 10（前面是 SPXW、QQQ、MU、SPY、SPX、NVDA、SMH、AMD、TSLA） | 加 |
| AI / 半导体链 | DELL 155、AMAT 43、TSM 38、ARM 31、ASML 30、LRCX 24 | QQQ 当前的领涨板块，SMH（149）已有但缺成分；QXS 扩展的"哪类龙头先动" | 加 |
| NDX 大权重缺口 | CRWD 36、COST 22、APP 22、PANW 19 | NDX 前 30 权重里本地没有的、期权量还够的 | 加 |
| 重复或量小 | GOOG 53（同 GOOGL）、XSP 50（同 SPX）、GS 38、XLK 16、DIA 11、ADBE / QCOM / INTU / TXN / PEP / CSCO / BKNG / ISRG / TMUS（< 15） | 和已有的重复，或权利金太小、报价稀 | 不加 |
| 杠杆 / 波动率 ETF 的期权 | QLD 0.5、UPRO 2、SOXS 21、VXX 1、UVIX 1、SVXY 0.1、VIXW 2 | 期权量极小；LETF 调仓信号用 AUM 数据（免费），不靠期权 | 不加 |

## 四、实测（4 并发；探针在 `temp/ib3dl/`，不入库）

| 端点 | 请求形状 | 实测 |
|---|---|---|
| 1 分钟 NBBO | `expiration='*'` + max_dte，一天一请求 | 2016 / 2018 每标的日 0.4–1.9 MB、6–20 s，偶发 40–60 s；dte45 在 2024 QQQ 7.5 MB / 13 s；整月 SPXW 2020-03 dte45 8,559 万行 162 s |
| Greeks 一阶 1 分钟 | 同上 | 2016-03-15 QQQ 单到期 9.3 万行、4 s |
| trade_quote | 同上 | QQQ dte2 一天 30 万行 3–7 s（冷热、通配与逐到期日都一样）；2024 SPXW dte10 54 万行、7.5 MB |
| 1 秒 NBBO | **逐行权价、call+put 一请求**，一天一请求 | 11–12 万行/s（逐合约分开只有 7.3–8.1 万）；每合约日 0.14 MB。行权价通配或 `strike_range` 只取 10 分钟就要 94–242 s 且断流；多日请求被拒（"limited to intervals of at least 1 minute"） |
| tick NBBO | 同上 | 约 100 万行/s；42 合约全天 1,927 万行、77 MB（约 1 秒的 13 倍） |

- **在途请求硬上限 4**：第 5 个起服务端直接回 `RESOURCE_EXHAUSTED: Too many concurrent requests`（文档说的排队只适用于 Terminal REST）。被杀的进程在服务端的请求会继续占槽一段时间，算可重试。
- 多开 gRPC 通道：+5–10%，在噪声内。解码可忽略：单请求 95% 以上的时间是收流；1 秒单请求约 1.1–1.3 s 是服务端生成时间，所以 call、put 并成一个请求最有效（+50%）。
- 1 分钟：现有"一天一请求、通配 + max_dte"已是最快；逐到期日多日一请求没有更快。
- 客户端对比（thetadatadx 0.10.0 vs 官方 SDK + 原 thetadecode）：1 秒 109 vs 114 千行/s，tick 逐行权价 1,108 vs 989 千行/s，1 分钟 271 vs 251–367 千行/s，瓶颈在服务端。2026-11-30 因 thetadecode 维护成本改用 thetadatadx（见决策笔记）。
- 行序由服务端定，同一请求两次可能不同；比对按天、按（合约, 时间）排序。

### 超集核验（`probe_superset.py`，QQQ 2024-05-13 当天到期 443C）

| 超集 | 推出的子集 | 结果 |
|---|---|---|
| tick 报价（124.7 万行） | 1 秒（24,301 行）、1 分钟（406 行） | 每个时间戳取它之前最后一笔 tick，全部列一致；只有 09:30:00 首行不同（服务端在首笔报价前填空），tick 从 09:29 起请求即可 |
| trade_quote | 1 分钟 OHLC（含 volume、count）、纯 trade | 405 个有成交的分钟全部一致 |
| 1 分钟 dte45、09:30–16:15 | dte10、09:30–16:00 | `load_range` 现成做法 |

不是超集：Greeks 1 分钟没有 size / exchange / condition；报价表没有 `underlying_price`；OI 推不出来。现价带只下 tick 体积约 13 倍、时间约 3 倍，**定为 1 秒为主，tick 只抽 20 天**（2026-11-30）。

trade_quote 不能代替报价：它只在成交那一刻带 NBBO。2024-06-11 QQQ 当天到期最活跃的 465C 也只有 33% 的秒有成交，460C 最长 31 分钟没有成交。

## 五、TODO

下载期间同一时间只开一个下载进程；搬移或删除前先确认没有下载在跑。

**开下前要定**
- [ ] 2016–19 落盘位置：先建 IB3 封存目录，还是先进 `data/extra`（下载机直接上传 bucket，若要封存，下载机那边要另设根目录）
- [ ] IB3 红线"逐笔只限 QQQ 正股成交"：trade_quote、1 秒、tick 用于研究前要改
- [x] 旧文件原地改写；下载等 A1；IB3 保持隔离；下载放另一台电脑、直传 HF（2026-11-30）
- [x] 1 秒为主、tick 只抽 20 天（2026-11-30）
- [x] 新增 10 只：加（2026-11-30）
- [x] 下载客户端换成 thetadatadx（2026-11-30，PR #125）

**下载器**（按 IB2 规矩开分支、走 PR）
- [x] A1 下载存原生格式、视图认两种格式（e445a64）
- [x] A2 `option-trade-quote`、`option-greeks1`（6a3e431）
- [x] A3 `option-quote-band`：当天一次 EOD 定到期日与行权价（ATM 取最近到期收盘的平价行权价，`--band` 现价带 %、`--nexp` 最近 N 个到期，不给就是 max_dte 内全链），每个"行权价·日"一个请求（`right='both'`），一天的请求在同一个槽里依次发、多天并行占满 4 槽；单个行权价断流 / 瞬时错误就地重试 5 次

**下载（B 线，档次与依赖见二）**：4 个槽一直排满，前一档跑完再跑下一档；每档下完按文件夹同步 HF bucket。
- [ ] B0 → B1 → B2 → B3 → B4 → B5；有余量再做六的"能下但不下"
- [ ] 全部下完后用 `hive.py audit` 和逐格核对总目标，缺口另列

**每天**
- [ ] 看前一天日志：失败块、`.nodata` 数、断流次数（`Stream removed`）、累计行数、磁盘余量
- [ ] 每完成一个标的 × 端点，抽 3 天和本地 EOD 交叉核对

**移除被超集覆盖的子集**（删除不可恢复：先抽样核对，再经用户确认才删）
- [ ] QQQ、SPY 的 `0930-1600_dte10`：对照 `0930-1615_dte45` 过滤后逐值相同

**退订前（续费日前 ≥ 2 天）**
- [ ] 没有 `_partial`，`--plan` 无缺块（或缺块已列清单确认放弃）
- [ ] 每个端点随机 20 块重新下载逐值比对
- [ ] **在 ThetaData 后台取消续费**，截图留证
- [ ] 数据保留、订阅计费周期两问（见 #10 的 2026-10-10 评论，原 #4）

## 六、不在此目标内

- Standard 下不了：2012-06 → 2015-12 的期权；正股与指数价格（Greeks 的 `underlying_price` 部分代替）；正股逐笔 NBBO；二三阶 Greeks、成交 Greeks；Flat Files（要 Pro）。
- 能下但不下：纯 `trade`（trade_quote 已包含）；期权 1 分钟 OHLC（由 trade_quote 聚合）；其余标的的 trade_quote；不限 dte 的 EOD / OI；VIXW、XSP。
- 原有的例外沿用 #113：SOXL 的 NBBO 全天是 dte30；RUTW 另有 dte1 全天 NBBO（2021-01 → 2024-06）；尾盘 NBBO 15:00–16:00 dte10（RUTW、SPXW、QQQ）；at-time 五个时点 dte10；SOXL put EOD dte45；FB 是 META 2022-06 改名前的代码。较晚上市的标的（IBIT、COIN、HOOD、META、SOFI、PLTR、TSLL、MRNA，新增的 DELL 2018-12、CRWD 2019-06、APP 2021-04、ARM 2023-09）之前的月份是 `.nodata`。2016–19 是第二留出段，定落盘位置前研究代码不读。

期间是计划范围，下完后要逐格核对实际文件。
