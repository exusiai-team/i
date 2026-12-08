# Agent Note: 期权下载按交易时段与官方高频名单分组：G3 / G4 的 1 分钟改 dte45，trade_quote 改不限到期日

Status: implemented

## Problem

原来的规格是按「指数 / ETF / 个股」和经验挑的「A 档」定的：
- 1 分钟 NBBO：除指数、QQQ、SPY 外，一律 dte10、09:30–16:00。
- trade_quote：QQQ、SPY、IWM、SPXW 加 A 档 12 只，dte10。

2026-12-02 核对期权交易时段后发现两个问题：
1. **IWM、GLD、XLF 的期权本来就交易到 16:15**，我们的 1 分钟却截在 16:00，收盘后那 15 分钟全段都缺。QQQ、SPY 当初正是为了这一段（D3）才改成 16:15。
2. **A 档是凭经验挑的。** 交易所从 2026-10-19 起给一份官方名单开放延长时段（Cboe C1、NYSE American）。入选门槛是日均期权 15 万张、市值 500 亿美元、日均成交 1000 万股，每半年更新一次。这份名单就是官方认定的高流动性期权，标准客观、可复核。

用户要求：按官方名单重新分组；官方名单上的标的，1 分钟 NBBO 给 dte45，trade_quote 给全部到期日。

## Decision

**分组（79 只）：**

| 组 | 内容 | 期权交易时段 |
|---|---|---|
| G1 | 交易载体：QQQ、SPX、SPXW | 到 16:15，另有夜盘 |
| G2 | VIX、RUT、RUTW | 到 16:15，另有夜盘 |
| G3 | 官方高频 ETF：SPY、IWM、GLD、XLF | 到 16:15 |
| G4 | 官方高频个股 19 只（含 TSM；META 带 FB 段） | 到 16:00 |
| G5 | NDX 类：NDX、NDXP、XND | 到 16:15 |
| G6 | 其它 ETF 20 只 | 到 16:00 |
| G7 | 其它个股 26 只 | 到 16:00 |

规格的变动写在 `manifest.G3` / `G4` 里：

- **1 分钟 NBBO**
  - B3-12：IWM、GLD、XLF 改为 dte45、09:30–16:15，全段重下。
  - B3-13：G4 的 19 只加 FB 改为 dte45、09:30–16:00。原 B3-11（FB 2021-07 → 2022-06 的 dte10）并入 B3-13；B3-8 去掉 TSM。
- **Greeks**：B1-6，IWM 改为 dte45、09:30–16:15。
- **trade_quote**：B4-2 里 QQQ、G3、G4、FB 改为不限到期日（`SYM:all`，文件名为 `dteNone`），QQQ、SPY、IWM 原有的 dte10 由此重下；SPXW 仍是 dte10，dte≤10 已占它 95% 的成交，不动；NDXP、SMH、TQQQ 不在官方名单，保持 dte10。
- **thetadl**：放开 `SYM:all`，只对 `UNLIMITED_DTE = {option-trade-quote}` 生效；报价类端点仍必须写 `SYM:N`，因为单日全链太大。`_superset` 本来就把 `max_dte=None` 当作任意 dte 的超集，读取层不用改。

**依据**（实测和估算）：
- 1 分钟 dte45 与 dte10 的体积比：QQQ、SPY 2020–26 共 82 个月两种规格都有，中位数 2.5 倍，p10–p90 是 2.2–4.2 倍。G4 现有 dte10 共 21.3 GB，改 dte45 约 55 GB；IWM、GLD、XLF 约 13 GB。
- trade_quote 不限 dte 多出多少：2024 年 EOD 的成交笔数中 dte≤10 的占比，QQQ、SPY 是 89%，大权重个股 64–78%，其余 33–61%。笔数越多的标的近月占比越高，按笔数加权，不限 dte 约为 dte10 的 1.3–1.5 倍，估约 80 GB（含 QQQ、SPY、IWM 重下）。
- 吞吐：服务端一直是 4 个槽并行，单个请求的出数速度和 dte 无关，总用时大致跟行数成正比。服务端若报「请求太大」，`_isolate` 会自动按到期日拆开请求，那几天会变慢，但不会失败。

**这次不做的**（用户 2026-12-02 定）：QQQ 1 秒补齐、SPXW 1 秒、tick 抽样、指数夜盘（GTH）。curb 时段（16:15–17:00）和个股盘前盘后（2026-10-19 起才有，只有两周）也不下。

## Alternatives considered

- **trade_quote 统一到 dte45，不放开到全部到期日**：dte≤45 已覆盖 77–97% 的成交，不用改 thetadl 的约束。没采用：用户要全部到期日；多出的量只有约 10%，而 dte45 和不限之间那部分正是远月和 LEAPS 的大单，资金流信号里最有信息的就在这里。
- **SPXW 的 trade_quote 也改成不限**：同一数据集里规格统一。没采用：dte≤10 已占 95% 的成交，重下 SPXW 全段（现有 14 GB）的收益太小。
- **按 IB3 的经验继续用 A 档**：不用改批次。否掉：A 档漏了 MU、NFLX、INTC、TSM、PLTR 这些 QQQ 成分股和半导体链，又放进了 SMH、TQQQ 这种量不够门槛的；官方名单可复核，以后也能跟着它的半年更新同步。
- **G4 的 1 分钟收到 16:15**：和 G3 对齐。否掉：个股期权的盘后段 2026-10-19 才开，之前的历史在 16:00 以后没有数据，只是白白多请求。

## Consequences

- 收益：IWM、GLD、XLF 补上收盘后 15 分钟；官方高频标的的 1 分钟能看到期限结构；trade_quote 覆盖了远月和长期合约（LEAPS）的资金流。
- 代价：
  - 新增和重下合计约 150 GB、2 天左右，在订阅余量以内；
  - 旧的子集规格还留在 bucket：QQQ、SPY、IWM 的 trade_quote dte10，以及 IWM、GLD、XLF 和 G4 的 1 分钟 dte10。核对新规格是否逐值包含旧规格后再删，删除要用户确认；
  - 官方名单每半年更新一次，入选的标的变了，G3 / G4 也要跟着改。
- 测试：
  - `test_thetadl_tickers.py::test_all_dte_only_for_trade_quote`：`SYM:all` 只放给 trade_quote，文件名为 `dteNone`；
  - `test_theta_standard_queue.py::test_real_manifest`：42 批，以及新批次的参数；
  - thetadl 和队列相关测试 117 项通过。
