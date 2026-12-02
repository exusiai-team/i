"""Standard 订阅月下载批次清单（issue #10，B 线）：一行一批 = 一次 thetadl.main 调用，run.py 按这里的顺序续传执行。
python -B IB2/sellput/explore/theta_standard/manifest.py      打印批次清单（不联网）

B0–B4 的下载命令以本文件为正本（IB2/DOWNLOAD.md 二「下载优先级」只写每档的内容与估时，引用这里）：
- 用 `;` 连在一行的两条命令拆成两批；`<个股 / ETF 各 :10，SOXL:30>`、`<61 只各 :120>` 这类占位展开成真实标的。
- 61 只 = DOWNLOAD.md 一「全部 79 只」里的原 66 只去掉 QQQ、SPY、IWM、SPXW、VIX；其中指数 SPX、RUT、RUTW 的 1 分钟是
  :45 加 --window 0930-1615（单独一批），SOXL :30，其余 57 只个股 / ETF :10；EOD / OI 一律 :120。
- B5（已有 2020–26 数据改存原生格式）不在本清单：从 bucket 拉旧文件、`python download/convert.py` 就地转原生格式、
  再按文件夹同步。转换脚本由别人写，到时另加入口；这里只留占位 B5 = []。
"""
from __future__ import annotations

TS = ['--tier', 'standard']                              # $T
A = ['--start', '2016-01-01', '--end', '2019-12-31']     # $A：2016–19 第二留出段
W = ['--window', '0930-1615']                            # $W
END = ['--end', '2026-10-31']                          # 总目标止于 2026-10；不写 --end 会跟着日历多下新月份
S16 = ['--start', '2016-01-01', *END]
S2211 = ['--start', '2022-11-01', *END]


def year(y: int) -> list[str]:
    return ['--start', f'{y}-01-01', '--end', f'{y}-12-31']
NEW = ['--newest-first']

# DOWNLOAD.md 一「全部 79 只」
INDEX = ['RUT', 'RUTW', 'SPX', 'SPXW', 'VIX']
NDX = ['NDX', 'NDXP', 'XND']
ETF = ['ARKK', 'EEM', 'EWZ', 'FXI', 'GDX', 'GLD', 'HYG', 'IBIT', 'IWM', 'KRE', 'QQQ', 'SLV', 'SMH', 'SOXL', 'SOXX',
       'SPY', 'SQQQ', 'TLT', 'TQQQ', 'TSLL', 'USO', 'UVXY', 'XBI', 'XLE', 'XLF']
STOCK = ['AAPL', 'AMD', 'AMZN', 'AVGO', 'BA', 'BABA', 'BAC', 'COIN', 'FB', 'GME', 'GOOGL', 'HOOD', 'INTC', 'JPM', 'LLY',
         'MARA', 'META', 'MRNA', 'MSFT', 'MSTR', 'MU', 'NFLX', 'NIO', 'NKE', 'NVDA', 'ORCL', 'PFE', 'PLTR', 'PYPL', 'SMCI',
         'SNAP', 'SOFI', 'TSLA', 'UNH', 'WMT', 'XOM']
ADDED = ['DELL', 'AMAT', 'TSM', 'ARM', 'ASML', 'LRCX', 'CRWD', 'COST', 'APP', 'PANW']   # 本月新增 10 只（DOWNLOAD.md 的顺序）
ORIG66 = INDEX + ETF + STOCK
CORE = ['QQQ', 'SPY', 'IWM', 'SPXW', 'VIX']                 # B0 已下 2016–19 的 5 只
REST61 = [s for s in ORIG66 if s not in CORE]
REST_INDEX = [s for s in REST61 if s in INDEX]              # SPX、RUT、RUTW：1 分钟 dte45、0930-1615
REST_EQ = [s for s in REST61 if s not in INDEX]             # 58 只个股 / ETF：1 分钟 dte10（SOXL dte30）
A_LIST = ['NVDA', 'MSFT', 'META', 'AVGO', 'AAPL', 'AMZN', 'GOOGL', 'TSLA', 'AMD', 'SMH', 'TQQQ']   # A 档（不含 NDXP / SPY / IWM）
# 2026-12-02 用户定的分组（见 .agents/notes/implemented/process/2026-12-02-theta-groups-dte45-tq-all.md）：
# G3 / G4 = 交易所 2026-10-19 起延长时段的官方名单（日均期权 15 万张、市值 500 亿、日均成交 1000 万股）与 79 只的交集。
# G3 官方高频 ETF 交易到 16:15；G4 官方高频个股 16:00 收（盘后段 10-19 才有，只两周，不下）。FB 是 META 改名前的段。
G3 = ['SPY', 'IWM', 'GLD', 'XLF']
G4 = ['AAPL', 'AMD', 'AMZN', 'AVGO', 'BABA', 'BAC', 'GOOGL', 'HOOD', 'INTC', 'META', 'MSFT', 'MU', 'NFLX', 'NVDA',
      'ORCL', 'PFE', 'PLTR', 'TSLA', 'TSM']


def dte(syms, n):
    return [f'{s}:{n}' for s in syms]


def eq_1m(syms):
    """个股 / ETF 的 1 分钟 NBBO：SOXL 沿用 #113 的 dte30，其余 dte10。"""
    return [f'{s}:30' if s == 'SOXL' else f'{s}:10' for s in syms]


BAND1S = ['--interval', '1s', *W, '--band', '3', '--nexp', '2']
# QQQ 是交易载体：IB3 选腿的虚值档最远 3%（IB3/research/legs.py 的 XG），现价带按当天收盘平值划，留盘中 ±2% 的余量 → ±5%；
# 到期日取最近 3 个（0DTE、次日、再一个）。不下 1 秒全链（2026-11-30 用户定：IB3 不交易深虚值与远月，全链 ~105 h / 190–450 GB）
QQQ1S = ['--interval', '1s', *W, '--band', '5', '--nexp', '3']

# (批名, 档, thetadl.main 的参数)；顺序即下载顺序
BATCHES: list[tuple[str, str, list[str]]] = [
    # B0：2016–19 第二留出段核心 → QQQ、SPY 1 分钟 dte45 0930-1615 全段
    ('B0-1', 'B0', ['option-quote', 'IWM:10', *TS, *A]),
    ('B0-2', 'B0', ['option-quote', 'SPXW:45', 'VIX:45', *W, *TS, *A]),
    ('B0-3', 'B0', ['option-eod', *dte(CORE, 120), *TS, *A]),
    ('B0-4', 'B0', ['option-oi', *dte(CORE, 120), *TS, *A]),
    ('B0-5', 'B0', ['option-quote', 'QQQ:45', 'SPY:45', *W, *TS, *S16, *NEW]),
    # B1：trade_quote 4 只 dte10（先 2022-11 起、再 2016 → 2022-10）；Greeks 一阶 1 分钟 2016–19
    ('B1-1', 'B1', ['option-trade-quote', *dte(['QQQ', 'SPY', 'IWM', 'SPXW'], 10), *W, *TS, *S2211, *NEW]),
    ('B1-2', 'B1', ['option-trade-quote', *dte(['QQQ', 'SPY', 'IWM', 'SPXW'], 10), *W, *TS,
                    '--start', '2016-01-01', '--end', '2022-10-31']),
    ('B1-3', 'B1', ['option-greeks1', 'QQQ:45', 'SPY:45', *W, *TS, *A]),
    ('B1-4', 'B1', ['option-greeks1', 'IWM:10', *TS, *A]),
    ('B1-5', 'B1', ['option-greeks1', 'SPXW:45', *W, *TS, *A]),
    ('B1-6', 'B1', ['option-greeks1', 'IWM:45', *W, *TS, *A]),        # IWM 交易到 16:15：对齐 QQQ / SPY（原 B1-4 是 dte10 到 16:00）
    # B2：1 秒 QQQ、SPXW 现价带 2022-11 起；tick 抽 2024-06 一整月
    ('B2-1', 'B2', ['option-quote-band', 'QQQ:10', *QQQ1S, *TS, *S2211, *NEW]),
    ('B2-2', 'B2', ['option-quote-band', 'SPXW:10', '--interval', '1s', *W, '--band', '5', '--nexp', '2', *TS, *S2211,
                    *NEW]),
    ('B2-3', 'B2', ['option-quote-band', 'QQQ:10', 'SPXW:10', '--interval', 'tick', '--window', '0929-1615', '--band', '3',
                    '--nexp', '2', *TS, '--start', '2024-06-01', '--end', '2024-06-30']),
    # B3：其余 61 只 2016–19；NDX 类 3 只、新增 10 只全段
    # 58 只 × 4 年太大，按年拆批：下完一年就同步一次（EOD / OI 同理）
    *[(f'B3-1-{y}', 'B3', ['option-quote', *eq_1m(REST_EQ), *TS, *year(y)]) for y in (2019, 2018, 2017, 2016)],
    ('B3-2', 'B3', ['option-quote', *dte(REST_INDEX, 45), *W, *TS, *A]),
    *[(f'B3-3-{y}', 'B3', ['option-eod', *dte(REST61, 120), *TS, *year(y)]) for y in (2019, 2018, 2017, 2016)],
    *[(f'B3-4-{y}', 'B3', ['option-oi', *dte(REST61, 120), *TS, *year(y)]) for y in (2019, 2018, 2017, 2016)],
    ('B3-5', 'B3', ['option-quote', *dte(NDX, 45), *W, *TS, *S16]),
    ('B3-6', 'B3', ['option-eod', *dte(NDX, 120), *TS, *S16]),
    ('B3-7', 'B3', ['option-oi', *dte(NDX, 120), *TS, *S16]),
    ('B3-8', 'B3', ['option-quote', *dte([s for s in ADDED if s not in G4], 10), *TS, *S16]),   # TSM 属 G4，由 B3-13 按 dte45 下
    ('B3-9', 'B3', ['option-eod', *dte(ADDED, 120), *TS, *S16]),
    ('B3-10', 'B3', ['option-oi', *dte(ADDED, 120), *TS, *S16]),
    # G3 的 IWM、GLD、XLF 1 分钟改 dte45、09:30–16:15（原 dte10 到 16:00，缺收盘后 15 分钟）；SPY 已是这个规格
    ('B3-12', 'B3', ['option-quote', *dte(['IWM', 'GLD', 'XLF'], 45), *W, *TS, *S16]),
    # G4 官方高频个股 1 分钟改 dte45（原 dte10）；FB 段一并按 dte45 下（取代原 B3-11 只补 2021-07 → 2022-06 的 dte10）
    ('B3-13', 'B3', ['option-quote', *dte([*G4, 'FB'], 45), *TS, *S16]),
    # B4：1 秒 A 档 13 只；trade_quote A 档 12 只；NDXP 1 秒先量一个月；1 秒 QQQ / SPY / SPXW 2016 → 2022-10 回补；1 秒 B 档
    ('B4-1', 'B4', ['option-quote-band', *dte(['SPY', 'IWM', *A_LIST], 10), *BAND1S, *TS, *S2211, *NEW]),
    # trade_quote：QQQ + G3 + G4 + FB 不限到期日（SYM:all；QQQ / SPY / IWM 原 dte10 由此重下）；SPXW 已有 dte10 不动；
    # NDXP、SMH、TQQQ 不在官方名单，保持 dte10
    ('B4-2', 'B4', ['option-trade-quote', *[f'{s}:all' for s in ['QQQ', *G3, *G4, 'FB']], *dte(['NDXP', 'SMH', 'TQQQ'], 10),
                    *W, *TS, *S16, *NEW]),
    ('B4-3', 'B4', ['option-quote-band', 'NDXP:10', *BAND1S, *TS, '--start', '2026-10-01', '--end', '2026-10-31']),   # 先量一个月
    ('B4-4', 'B4', ['option-quote-band', 'QQQ:10', *QQQ1S, *TS, '--start', '2016-01-01', '--end', '2022-10-31']),
    ('B4-5', 'B4', ['option-quote-band', 'SPY:10', *BAND1S, *TS, '--start', '2016-01-01', '--end', '2022-10-31']),
    ('B4-6', 'B4', ['option-quote-band', 'SPXW:10', *BAND1S, *TS, '--start', '2016-01-01', '--end', '2022-10-31']),
    ('B4-7', 'B4', ['option-quote-band', 'TLT:10', 'GLD:10', 'IBIT:10', *BAND1S, *TS, *S2211]),
]

# B5：从 bucket 拉 2020–26 旧文件 → `python download/convert.py` 就地转原生格式 → 按文件夹同步。转换脚本由别人写，此处占位。
B5: list[tuple[str, str, list[str]]] = []

# 暂停的批：队列默认跳过（run.select），--only 点名照样能跑。2026-12-01 用户定：1 秒 / tick 现价带先停——
# 只能单日逐合约请求（每合约·日 1.5–4.5 s），信号层用不上；成本校准先用已下完的 trade_quote（成交时刻的 NBBO），
# 它覆盖不到的情形再按样本补 1 秒。B4-2（trade_quote）不停。
PAUSED = {'B2-1', 'B2-2', 'B2-3', 'B4-1', 'B4-3', 'B4-4', 'B4-5', 'B4-6', 'B4-7'}

TIERS = sorted({t for _, t, _ in BATCHES})

assert len(ORIG66) == 66 and len(REST61) == 61 and len(REST_INDEX) == 3 and len(REST_EQ) == 58
assert set(G3 + G4) <= set(ETF + STOCK + ADDED) and len(G3) == 4 and len(G4) == 19
assert len({b for b, _, _ in BATCHES}) == len(BATCHES), '批名重复'
assert PAUSED <= {b for b, _, _ in BATCHES}, '暂停名单里有不存在的批'


def main():
    for name, tier, args in BATCHES:
        print(f'{name:6} {tier}  thetadl {" ".join(args)}')
    counts = {t: sum(1 for _, x, _ in BATCHES if x == t) for t in TIERS}
    print(f'共 {len(BATCHES)} 批：' + '，'.join(f'{t} {n}' for t, n in counts.items()))


if __name__ == '__main__':
    main()
