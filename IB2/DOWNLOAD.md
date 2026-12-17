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
| 1 分钟 NBBO 全天 | **G3 官方高频 ETF 其余 3 只：IWM、GLD、XLF**（2026-12-02 改） | **dte45，09:30–16:15** | 2016-01 → 2026-10 | 全段重下（B3-12） | 这 3 只交易到 16:15，原 dte10 到 16:00 缺收盘后 15 分钟；dte45 实测约是 dte10 的 2.5 倍 |
| 1 分钟 NBBO 全天 | **G4 官方高频个股 19 只**：AAPL、AMD、AMZN、AVGO、BABA、BAC、GOOGL、HOOD、INTC、META（含 FB 段）、MSFT、MU、NFLX、NVDA、ORCL、PFE、PLTR、TSLA、TSM（2026-12-02 改） | **dte45，09:30–16:00** | 2016-01（或上市起）→ 2026-10 | 全段重下（B3-13） | 原 dte10 21 GB → 约 55 GB；盘后 16:00–16:15 从 2026-10-19 才有，不下 |
| 1 分钟 NBBO 全天 | 其余股票与 ETF（G6 20 只、G7 17 只；另 SPX、RUT、RUTW 3 只指数见上） | dte10，09:30–16:00 | 2016-01 → 2026-10 | 2016–19 | SOXL 2016–19 存的是 dte30（dte10 的超集） |
| 1 分钟 NBBO 全天 + EOD / OI | 新增 10 只：DELL、AMAT、TSM、ARM、ASML、LRCX、CRWD、COST、APP、PANW | dte10，09:30–16:00（TSM 属 G4，按 dte45）；EOD / OI dte120 | 2016-01（或上市起）→ 2026-10 | 全段（新标的） | AI / 半导体链与 NDX 大权重缺口（见三）；~10 GB |
| 1 分钟 Greeks 一阶 + IV | QQQ、SPY、SPXW、IWM | dte45，09:30–16:15（IWM 2026-12-02 由 dte10 到 16:00 改，B1-6） | 2016-01 → 2019-12 | 全部（新数据集） | **带 `underlying_price`**：2016–19 每分钟现价的唯一来源；~6 GB |
| 逐笔成交 + 当时 NBBO（trade_quote） | **QQQ + G3（SPY、IWM、GLD、XLF）+ G4（19 只，含 FB 段）**（2026-12-02 改） | **不限到期日**（`SYM:all`），09:30–16:15 | 2016-01（或上市起）→ 2026-10 | 全部（B4-2；QQQ、SPY、IWM 原 dte10 重下） | 2024 年成交笔数里 dte≤10 占：QQQ / SPY 89%、大权重个股 64–78%、其余 33–61%；按笔数加权，不限 dte 约是 dte10 的 1.3–1.5 倍，估 ~80 GB |
| 逐笔成交 + 当时 NBBO（trade_quote） | **其余 54 只**：SPXW、NDXP、SMH、TQQQ（原 dte10）；SPX、VIX、RUT、RUTW、NDX、XND；G6 其余 18 只、G7 26 只（2026-12-08 改） | **不限到期日**，09:30–16:15 | 2016-01（或上市起）→ 2026-10 | B8（SPXW、NDXP、SMH、TQQQ 整段重下） | 全部 79 只统一成一个超集规格；订阅期空槽多出约两周，补齐只有 Standard 能下的逐笔（`--plan` 上沿估 86 GB）。重下完 4 只的 dte10 旧文件成子集，抽样核对、用户确认后再删 |
| 1 秒 NBBO 现价带 | **QQQ** | 最近 **3** 个到期、现价 **±5%**，09:30–16:15 | 2016-01 → 2026-10 | 全部（新数据集，B6-QQQ；2025-10 → 2026-10 已有） | 交易载体、成本校准：IB3 选腿的虚值档最远 3%（`IB3/research/legs.py` 的 XG），带子按当天收盘平值划，留盘中 ±2% 余量；2022-11 起实测外推 ~35 GB / ~15 h，全段 ~37 h。**不下全链**（2026-11-30 定：IB3 不交易深虚值与远月；全链 ~105 h、190–450 GB） |
| 1 秒 NBBO 现价带 | SPXW | 最近两个到期、现价 ±5%（每天 ~210 个行权价） | 2016-01 → 2026-10 | 全部（B6-SPXW） | 交易载体；全链 dte45 要 ~550 h，下不完；2022-11 起 ~60 GB / ~23 h，全段 ≤ ~62 h（2022-05 以前不是天天到期，应更少） |
| 1 秒 NBBO 现价带 | SPY；A 档 12 只：IWM、NVDA、MSFT、META（含 FB 段）、AVGO、AAPL、AMZN、GOOGL、TSLA、AMD、SMH、TQQQ | 最近两个到期、现价 ±3% | 2016-01 → 2026-10 | 全部（B6-SPY、B6-A） | QQQ 的主要方向来源：秒级领先滞后、同时快市的价差；每天合计 ~254 个行权价；2022-11 起 ~71 GB / ~28 h，全段 ~77 h |
| 1 秒 NBBO 现价带 | B 档 3 只：TLT、GLD、IBIT | 同上 | 2016-01（IBIT 上市起）→ 2026-10 | 全部（B6-B） | 跨资产冲击的秒级传导；全段 ~14 h |
| 1 秒 NBBO 现价带 | NDXP | 同上（行权价密，每天个数未测） | 有数据起（2018-02）→ 2026-10 | 全部（B6-NDXP） | 只当信号源；2022-11 起估 ~25 h，全段 ≤ ~68 h |

**2026-12-08 起总目标延到 2026-11（B7，用户定）**：上表全部规格（EOD、OI、1 分钟、trade_quote、1 秒现价带）补 2026-11 一个月，是 IB3 PLAN U5 说的"当前制度干净样本外"的起点；研究读它仍要用户点头。G4 的 1 分钟这个月收到 16:15（交易所 2026-10-19 起延长时段），之前的月份仍到 16:00。trade_quote 这个月全部 79 只都不限到期日。`--plan` 上沿估 22 GB（bucket 里 2026-10 一个月实为 12 GB）。Greeks 一阶 2020–26 不下（用户 12-08 定）。

**2026-12-03 起 1 秒现价带全段下（B6），tick 不下**（用户定，见[决策笔记](../.agents/notes/implemented/process/2026-12-03-theta-1s-full-span-b6.md)，取代 2026-12-01 的暂停）：B0–B4-2 已下完、4 槽空着，订阅期内不下就再拿不到；按组排优先级、按年拆批，时间不够时被截的是队尾。已有：QQQ 1 秒 ±5% / 3 个到期 2025-10 → 2026-10（13 个月、15 GB），2025-08、09 的日分片在 bucket `_parts`。

**代码改名与上市日**（2026-12-01，见[笔记](../.agents/notes/implemented/bug-fix/2026-12-01-thetadata-ticker-spans-meta-fb.md)）：ThetaData 按当时的代码存数据，Facebook 2022-06-09 以前是 FB；2021-07 → 2022-01 的「META」是元宇宙 ETF，已从 bucket 与本机删掉。`thetadl.TICKER_SPANS` 记每个代码的有效区间（FB、META 与 2016 年后上市的标的），区间外的整月不请求；`thetadl.RENAMES` 让读 META 自动接上 FB 段（存储仍按当时的代码）。新增 B3-11 补 Facebook 2021-07 → 2022-06 的 1 分钟报价，B4-2 加 FB。新加标的若改过名或 2016 年以后上市，要在 `TICKER_SPANS` 里补一行。

本月新增合计约 **450 GB**，4 并发约 **215 h ≈ 9 天**（按实测外推；留 1.5 倍余量也在 14 天内，一个月 4 槽约 720 h）。连同已有的 2020–26 数据约 91 GB（B5 已转成原生格式），bucket 合计约 **540 GB**。磁盘不作约束（用户 2026-11-30）。

1 秒的估算口径：每个"行权价·日"一个请求（call+put），~1.6 s，4 并发；每合约日 0.14 MB（QQQ ATM 实测，远月 / 深虚值和个股应更小，未实测）；行权价个数取本地 2024 年 EOD 每天最近两个到期、现价 ±3% 的中位：SPXW 126、SPY 64、QQQ 58、IWM 26、AVGO 22、META 21、MSFT 20、NVDA 18、TQQQ 13、AAPL / AMZN / GOOGL / TSLA / AMD / SMH 各 10、GLD 23、TLT 16、IBIT 12。

1 秒不下的：QQQ、SPXW 全链（IB3 只交易现价附近、最近几个到期）；SPX（AM 结算月度，SPXW 覆盖）、RUTW（IWM 覆盖）、NFLX、MSTR、COIN、MU、PLTR、SOXL、SLV（个股事件为主，和 QQQ 日内方向关系弱）、新增 10 只（先看 1 分钟有没有用）。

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
| **B 下载** | B0–B6：云端队列（GitHub Actions，2026-12-01 起；下载机连不上 HF，见 `sellput/explore/theta_standard/README.md`）；B5：本机 | 按下面「下载优先级」跑；B0–B6 每块下完上传 bucket 并核对，B5 按文件夹 `hf buckets sync` | 各档注明 | B0、B1、B3、B4-2 完成（2026-12-03 10:40）；B6 进行中（进度看 #10 的云端状态评论）；B5 完成 |
| **C 本机数据与读取** | 本机 | C1 IB3 读取层：`IB3/scripts/engine/options.py` 作 IB3 唯一的期权数据入口；`research/gex.py` 改走它；冻结的 28 个不动。测完在 IB3 提交一次，不推送 | 无 | 并进 C3（C2 已完成，只认原生格式，不再写两种都认的过渡版） |
| | | C2 本机数据换成原生格式 | B5 | 完成（B5 就在本机转换，本机 `data/extra` 已是原生格式；云端新下的 2016–19 数据要用时从 bucket 同步下来） |
| | | C3 收尾：IB2、IB3 视图删掉旧格式分支，`to_official` 只留列表端点的小转换，更新 #113 资料表 | C2 | IB2 完成（2026-12-01）：`thetadl` 视图只认原生格式，删时区换算、尾差还原与 NaN 还原（"没有价格"原样 0，有效报价 = ask > 0）；`tdxclient.to_official`、`hive._split_by_schema`、`convert.py`（B5 用完，见 git 历史）删掉；读取提速见 PERFORMANCE.md 三·第八轮。IB3 完成（IB3 01bd470：`options` 只认原生格式，gex / legs 等改走它）；#113 资料表待更新 |

- 旧数据不重下，本地转换：转换无损（官方格式与原生格式互逆，`convert.py` 每个文件转回核对），2026-11-30 本机核对 4 个整月，转换结果与 thetadatadx 实际下载的原生文件逐值相同、行序相同。原定下载机转换，实际在本机做完（B5，见下）。
- 2026-12-01 核对 bucket `extra/`：8,200 个 parquet，期权文件全是原生格式（本机有的 6,065 个逐个比大小一致、逐个读 schema；云端新下、本机没有的 1,569 个每个数据集抽 1 个），没有剩下官方格式的。
- 同一账户只能有一个会话：下载机跑着时，本机不能登录 ThetaData（探针、`thetaref`、联网测试都要等它停）。

### 下载优先级（B 线）

排序原则：① 只有 Standard 才拿得到、对 IB3 最有用的先下（订阅到期就没了）；② 只等 A1 就能下的先排上，让下载机在 A2 / A3 写代码期间不空转；③ 2020–26 已有数据不重下，改成本地转换（B5），不占 API。

| 档 | 内容 | 依赖 | 估时 |
|---|---|---|---|
| B0 | 2016–19 第二留出段核心：QQQ、SPY、IWM 1 分钟 dte10、SPXW、VIX 1 分钟 dte45 0930-1615、这 5 只的 EOD / OI dte120 → QQQ、SPY 1 分钟 dte45 0930-1615 全段（2016 → 2026-10，含 D3 的 16:00–16:15） | A1 | ~1 天 |
| B1 | trade_quote QQQ、SPY、IWM、SPXW dte10，先 2022-11 → 2026-10、再 2016 → 2022-10；Greeks 一阶 1 分钟 QQQ、SPY、IWM、SPXW 2016–19；B1-6（2026-12-02 加）IWM Greeks 改 dte45、到 16:15 | A2 | ~10 h |
| B2 | **取消**（2026-12-03）：1 秒 QQQ、SPXW 并入 B6 全段（参数不变，QQQ 已下的 2025-10 → 2026-10 自动跳过）；tick 不下 | — | — |
| B3 | 其余 2016–19：61 只的 1 分钟 + EOD / OI；NDX 类 3 只；新增 10 只（全段）；2026-12-02 加 B3-12（IWM、GLD、XLF 1 分钟 dte45 到 16:15）、B3-13（G4 19 只 + FB 1 分钟 dte45），删 B3-11（FB 段并入 B3-13） | A1 | ~2.5 天 |
| B4 | 只剩 B4-2（trade_quote：QQQ + G3 + G4 + FB 不限到期日，NDXP、SMH、TQQQ dte10；2026-12-02 改）：**完成**（2026-12-03 10:40）。原 1 秒批次（A 档、NDXP 试量、2016–22 回补、B 档）2026-12-03 并入 B6 全段 | A2 | 完成 |
| B6 | **1 秒 NBBO 现价带全段**（2026-12-03 用户定，取代 B2 与 B4 的 1 秒批次）：QQQ → SPXW → SPY → A 档 → B 档 → NDXP，每组 2016 → 2026-10 按年一批、从新到旧（见一的总目标表） | A3 | ~260 h（≈ 11 天，按 2022-11 起各行的实测外推按年数放大，±50%） |
| B7 | **全部规格补 2026-11**（2026-12-08 用户定）：trade_quote 79 只不限到期日 → 1 秒现价带 6 组 → 1 分钟（dte45 的 32 只到 16:15，含 G4；其余 46 只 dte10 到 16:00）→ EOD → OI。排在 B6 剩下的 NDXP 之前。EOD / OI 并进 2026 年文件后，远端会留下旧的 `_202601-202610` 年文件和可能先传上去的 `_202611` 月文件（同步只增不删）：新年文件核对上远端后，`cloud.prune_superseded` 一次删掉同目录、同规格、被它完全盖住的旧文件（用户 2026-12-08 同意），删了什么记进 #10 记录评论 | A1–A3 | `--plan` 上沿 22 GB，约半天 |
| B8 | **trade_quote 其余 54 只不限到期日**（2026-12-08 用户定）：B8-1 SPXW、NDXP、SMH、TQQQ 整段重下 + 6 只指数；B8-2 G6 其余 18 只 + G7 26 只；2016-01 → 2026-10，从新到旧 | A2 | `--plan` 上沿 86 GB，约 1–1.5 天 |
| B9 | **79 只 EOD、OI 全链**（2026-12-13 用户定，用足订阅剩下的时间）：到期上限 120 天 → 3650 天（含全部长期期权），2016-01 → 2026-11，按年一批、从新到旧。规格是 dte3650，`prune_superseded` 不动旧的 dte120；新文件核对后旧的成子集，删前另问用户 | A1 | 约 2.1 万个按月请求，估 3–5 GB、半天（未实测） |
| B10 | **Greeks EOD 79 只、全部到期日**（2026-12-13 用户定）：每天每个合约的 IV、一到三阶 Greeks、标的收盘价、OHLC、成交量、收盘 NBBO；接口 `expiration=*` 要逐天请求：thetadl 端点 `option-greeks-eod`，逐日下、按月成文件，数据集 `option_greeks_eod`（按月分区）；按年一批、从新到旧 | 新端点 | 约 21.7 万次逐天请求，估 5–15 GB、约 1 天 |
| B11 | **扩大标的池**（2026-12-13 用户定）：全部期权代码里 2016–2026 每年抽一天、按 dte≤45 期权成交额取前 300 的并集，去掉现有 79 只（估 300–400 只，含后来退市的）；下 EOD、OI dte120，2016-01 → 2026-11。抽样日是每年 6 月第二个周三；名单由 `pool.py` 在云端排（队列走到占位批 B11-0 时），存 bucket `_meta/pool/pool.json`，下一轮起 manifest 按名单展开成 EOD、OI 各 11 个年批 | 排名脚本 | 抽样约 6 万次请求、2 h；正式约 10 万次按月请求，估 5–10 GB、约 2 天 |
| B12 | **其余 46 只 1 分钟 dte10 → dte45**（2026-12-13 用户定）：09:30–16:00，2016-01 → 2026-11，按年一批、从新到旧；现有 dte10（SOXL 2016–19 的 dte30）的超集。时间不够先砍它 | A1 | 估 60–100 GB、4–5 天 |
| B13 | **参考数据补全**（2026-12-15 用户定）：利率 12 个代号补到 2016-01 起（现有只有 2024 起，帐号利率是 FREE 档，2024 年前很可能被拒）；79 只里 71 只股票与 ETF 的分红、拆股（thetadatadx 0.11.0 新接口，股票 Free 档，先试 AAPL）。`refdata.py` 在云端跑（队列走到占位批 B13 时，排在 B11 EOD 后、B11 OI 前），写 bucket `extra/ref/{rate,dividend,split}/`，汇总存 `_meta/ref/ref.json`，有它就不再排 B13；没权限的类别如实记下、不再重试 | 参考 | 约 150 次小请求、几分钟 |
| B14 | **B11 新增标的的 Greeks EOD**（2026-12-17 用户定）：约 990 只 dte120（与它们的 EOD / OI 同规格），2016-01 → 2026-11，按年一批、从新到旧，排在 B15 后。服务端只收单日请求，逐日下 | B11 | 请求数约 B10 的十几倍，粗估 4–10 天，以第一轮实测为准 |
| B15 | **补 2026-12**（2026-12-17 用户定：订阅 12 月底停，等不到 12 月走完）：一个占位批，每轮 `dec.py` 把 12 月新走完的日子按全部规格（trade_quote、1 秒现价带、1 分钟（46 只按 dte45）、EOD / OI dte3650、Greeks EOD，有名单时加新增标的的 EOD、OI、Greeks EOD）用 `thetadl --partial` 下成月内短块，存 bucket `partial/2026-12/<规格>/<起止日>/`（不进 extra/，与整月文件同名，读时按日期接起来）；进度记 `_meta/partial/dec.json`，下到 12-31 就不再排。排在 B14 前。订阅哪天停不知道（12-17 用户说不清）：其它批都完成后队列不收工，`cloud.py` 守着 B15，每 10 分钟看一次，过完一天就补一天（等的时候不占会话）；每次补之前 `dec.py` 先探一下订阅，连续两次被服务端明确拒绝（无权限 / 未认证 / 期权档位低于 Standard）才记 `ended`、不再排 B15，这时收工也不再开补漏链 | 全部 | 第一次约半天，以后每轮只补新走完的一两天 |
| B5 | 已有 2020–26 数据转成原生格式：**不重下**，`python download/convert.py` 就地转换（逐文件转回官方格式逐值核对，不过就不替换），再同步回 bucket。不占 API | 无 | **完成**（2026-11-30 → 12-01，本机）：6,065 个文件 0 失败，`convert.py --plan` 剩 0；91 GB 转换实跑约 2.3 h，zstd 19 压缩占约 90%、按线程线性伸缩；上传后 `sync --dry-run` 0 个待传、6,880 个相同，拉回 4 个与本机逐字节相同 |

吞吐不够时从后往前砍：B6 的 NDXP → B 档 → A 档的 2016–19 → SPY 的 2016–19。QQQ、SPXW 不砍。（暂停机制保留：`manifest.PAUSED` 里的批队列默认跳过，`--only` 点名照样能跑；2026-12-03 起名单为空。）

### 下载机命令（B 线）

下载队列：`IB2/sellput/explore/theta_standard/`（准备步骤见它的 README）。B0–B15 的每条命令以 `manifest.py` 为正本（159 批：B0 5、B1 6、B3 21、B4 1、B7 11、B6 66、B8 2、B9 22、B10 11、B11 1（名单排好后变成 22，B13 1 批插在它的 EOD 与 OI 之间）、B12 11、B15 1、B14（名单排好后 11），按这个顺序跑；B3 的 58 只个股 / ETF 与 61 只 EOD / OI、B6 的每组都按年拆批，下完一年同步一次；B7 只下 2026-11，其余截到 2026-10-31）。在下载机的 `IB2/` 下：

```
python sellput/explore/theta_standard/run.py --plan                       # 不联网，列每批状态与估算
python sellput/explore/theta_standard/run.py --sync --report > queue.log 2>&1; echo "EXIT_CODE=$?" >> queue.log
#   逐批下载；每批下完后台同步 HF 并逐个核对远端大小，下一批照常下；--report 往 #10 发进度；磁盘紧时加 --free
#   中断后重跑同一条命令即续传；只跑某几档用 --tier B0 B1，某几批用 --only B2-1
# B5 已在本机做完（2026-12-01），下载机不用再跑 convert.py
```

2026-12-01 起 B0–B4 改由云端队列跑（`cloud.py`，见 `sellput/explore/theta_standard/README.md`「云端队列」），云端在跑时下载机不能下载（同一账户一个会话）。当晚曾短暂搬回下载机（`cloud.py --local`），下载机经代理到 ThetaData 只有 Actions 的 1/3–1/5（`download/probe_nodes.py` 测了 189 个节点），同晚切回云端，下载机计划任务 `ThetaQueue` 已停用。

手动上传 bucket（B5 实测，经代理）：固定并发 8，约 7 MB/s、几乎不超时。默认自适应并发遇到抖动会降到 1，几乎停住；固定 32 时每条连接太慢，61 MB 的块大量超时重传，最后提交被服务端拒收（`xorb not found`），整轮一个文件都没登记。`hf buckets sync` 每 1000 个文件登记一次，中途断了这一批要重跑；已传上去的块会去重，重跑只补缺的。

```
$env:HF_XET_HIGH_PERFORMANCE=1; $env:HF_XET_FIXED_UPLOAD_CONCURRENCY=8   # PowerShell；Git Bash 用 export
uvx hf buckets sync data/extra hf://buckets/silverwolf-x/i/extra --exclude .thetadl.lock --exclude "*.parts/*" --exclude "*.tmp"   # 先 --dry-run
```

`--plan` 的体积估算按每天合约数上沿算，小标的的 1 秒现价带偏多很多；排期用总目标表里的实测外推。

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
- [x] 1 秒为主、tick 只抽 20 天（2026-11-30）→ 2026-12-03 改：1 秒现价带全段下（B6），tick 不下
- [x] 不下 1 秒全链，QQQ 改为现价带 ±5%、最近 3 个到期（2026-11-30）
- [x] 新增 10 只：加（2026-11-30）
- [x] 下载客户端换成 thetadatadx（2026-11-30，PR #125）

**下载器**（按 IB2 规矩开分支、走 PR）
- [x] A1 下载存原生格式、视图认两种格式（e445a64）
- [x] A2 `option-trade-quote`、`option-greeks1`（6a3e431）
- [x] A3 `option-quote-band`：当天一次 EOD 定到期日与行权价（ATM 取最近到期收盘的平价行权价，`--band` 现价带 %、`--nexp` 最近 N 个到期，不给就是 max_dte 内全链），每个"行权价·日"一个请求（`right='both'`），一天的请求在同一个槽里依次发、多天并行占满 4 槽；单个行权价断流 / 瞬时错误就地重试 5 次

**下载（B 线，档次与依赖见二）**：4 个槽一直排满，前一档跑完再跑下一档；每档下完按文件夹同步 HF bucket。
- [x] B5 旧数据转原生格式并同步 bucket（2026-12-01，本机）
- [ ] B0 → B1 → B3 → B4-2 → B7 → B6 → B8（云端队列；B0–B4-2 已于 2026-12-03 10:40 完成，B6 同日开下，12-08 只剩 NDXP 2016–23；B7、B8 2026-12-08 加）
- [ ] B7、B8 下完：服务端整天回无数据时下载器不报警，B7、B8 写的全部文件（含 2026-11）都要扫一遍文件尾的 date 统计对交易日，缺的天补进 bucket `_meta/repair/remaining.json`（已知 2019-08-28、2022-10-21 会缺）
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
- 能下但不下：纯 `trade`（trade_quote 已包含）；期权 1 分钟 OHLC（由 trade_quote 聚合）；Greeks 一阶 2020–26（2026-12-08 用户定，2026-12-13 再次定不下）；VIXW、XSP；tick NBBO（原 B2-3 抽 2024-06 一月，2026-12-03 用户定不下）。
- 原有的例外沿用 #113：SOXL 的 NBBO 全天是 dte30；RUTW 另有 dte1 全天 NBBO（2021-01 → 2024-06）；尾盘 NBBO 15:00–16:00 dte10（RUTW、SPXW、QQQ）；at-time 五个时点 dte10；SOXL put EOD dte45；FB 是 META 2022-06 改名前的代码。较晚上市的标的（IBIT、COIN、HOOD、META、SOFI、PLTR、TSLL、MRNA，新增的 DELL 2018-12、CRWD 2019-06、APP 2021-04、ARM 2023-09）之前的月份是 `.nodata`。2019 封存（2026-12-02 IB3 用户定：不进研究段、不当闸门，研究代码不读 2020-01-02 之前的数据；2016–18 不用）。

期间是计划范围，下完后要逐格核对实际文件。
