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

import json
from pathlib import Path

TS = ['--tier', 'standard']                              # $T
A = ['--start', '2016-01-01', '--end', '2019-12-31']     # $A：2016–19 第二留出段
W = ['--window', '0930-1615']                            # $W
END = ['--end', '2026-10-31']                          # B0–B6、B8 止于 2026-10；不写 --end 会跟着日历多下新月份
NOV = ['--start', '2026-11-01', '--end', '2026-11-30']   # B7：全部规格补 2026-11 一个月（2026-12-08 用户定）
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
ALL79 = ORIG66 + NDX + ADDED                                 # 含 FB（2022-06 以后的月份由 TICKER_SPANS 跳过）
Q45 = INDEX + NDX + ['QQQ'] + G3                             # 1 分钟 dte45、0930-1615（G1、G2、G3、G5）
REST46 = [s for s in ALL79 if s not in Q45 + G4 + ['FB']]    # G6、G7：1 分钟 dte10、0930-1600（2020 起 SOXL 也是 dte10）
TQ_UP = ['SPXW', 'NDXP', 'SMH', 'TQQQ']                      # trade_quote 原 dte10，B8 改不限到期日整段重下
TQ_IDX = ['SPX', 'VIX', 'RUT', 'RUTW', 'NDX', 'XND']         # 指数 trade_quote：B8 新下
TQ_REST = [s for s in REST46 if s not in TQ_UP]              # G6 其余 18 只 + G7 26 只：B8 新下


def dte(syms, n):
    return [f'{s}:{n}' for s in syms]


def eq_1m(syms):
    """个股 / ETF 的 1 分钟 NBBO：SOXL 沿用 #113 的 dte30，其余 dte10。"""
    return [f'{s}:30' if s == 'SOXL' else f'{s}:10' for s in syms]


BAND1S = ['--interval', '1s', *W, '--band', '3', '--nexp', '2']
# QQQ 是交易载体：IB3 选腿的虚值档最远 3%（IB3/research/legs.py 的 XG），现价带按当天收盘平值划，留盘中 ±2% 的余量 → ±5%；
# 到期日取最近 3 个（0DTE、次日、再一个）。不下 1 秒全链（2026-11-30 用户定：IB3 不交易深虚值与远月，全链 ~105 h / 190–450 GB）
QQQ1S = ['--interval', '1s', *W, '--band', '5', '--nexp', '3']
SPXW1S = ['--interval', '1s', *W, '--band', '5', '--nexp', '2']
# B6 的组（名, 标的, 现价带）：QQQ 参数与 2025-10 → 2026-10 已下的相同（文件名带 band / nexp，相同才会跳过）
B6_GROUPS = [('QQQ', ['QQQ'], QQQ1S), ('SPXW', ['SPXW'], SPXW1S), ('SPY', ['SPY'], BAND1S),
             ('A', ['IWM', *A_LIST, 'FB'], BAND1S), ('B', ['TLT', 'GLD', 'IBIT'], BAND1S), ('NDXP', ['NDXP'], BAND1S)]
B6_YEARS = list(range(2026, 2015, -1))


def year1s(y: int) -> list[str]:
    """B6 的年批：2026 截到总目标止期 2026-10-31。"""
    return ['--start', f'{y}-01-01', '--end', '2026-10-31' if y == 2026 else f'{y}-12-31']


def year_nov(y: int) -> list[str]:
    """B9、B12 的年批：2026 截到 2026-11-30（B7 已把总目标延到 2026-11）。"""
    return ['--start', f'{y}-01-01', '--end', '2026-11-30' if y == 2026 else f'{y}-12-31']


# B9、B12（2026-12-13 用户定，用足 Standard 订阅剩下的时间）：年份从新到旧
NEW_YEARS = list(range(2026, 2015, -1))
FULL = 3650   # 全链 EOD / OI 的到期上限：10 年，盖住全部长期期权；OI 端点必须写 SYM:N

# B11（2026-12-13 用户定）：扩大标的池。名单由 pool.py 在云端排出（每年 6 月第二个周三，dte ≤ 45 期权成交额前 300 的并集，
# 去掉 79 只），存本目录 pool.json（不入库；bucket _meta/pool/pool.json 是正本，cloud.py 每轮开跑先拉回）。
# 名单出来之前只有一个占位批 B11-0（参数 POOL_STEP）：cloud.py 走到它时起 pool.py 排名单，排完本轮收尾，下一轮按名单展开。
POOL_FILE = Path(__file__).resolve().with_name('pool.json')
POOL_STEP = '@pool'


POOL_VERSION = 2   # 2026-12-19 用户要再扩大：前 300 → 前 1000，抽样日加每年 12 月第二个周三（pool.py）。旧版名单当作没有，先重排


def pool_meta(path: Path = POOL_FILE) -> dict | None:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None


# 2026-12-19 用户定（看过 v2 新增 2,765 只的分层与长期性分析后）：只补 11 年里至少 9 年两次抽样都进前 1000 的 13 只，
# 其余新增不下、也不进 12 月每天补。名单 = v1（原扩池 989 只）+ 这 13 只。
POOL_EXTRA = ['MCK', 'FTNT', 'HPQ', 'SPXU', 'QLD', 'SHAK', 'XLB', 'EMR', 'HSBC', 'GD', 'MDLZ', 'O', 'SO']


def load_pool(path: Path = POOL_FILE) -> list[str] | None:
    """当前版本的名单：v1 加 POOL_EXTRA；没有名单，或是旧版（version < POOL_VERSION）都返回 None，B11 先排一个重排名单的占位批。"""
    m = pool_meta(path)
    if not m or m.get('version', 1) < POOL_VERSION:
        return None
    base = m.get('v1') or m['pool']
    return [*base, *(s for s in POOL_EXTRA if s not in base)]


def pool_v1(path: Path = POOL_FILE) -> list[str] | None:
    """扩大前（v1，前 300、只抽 6 月）的名单：12 月补里它们沿用原有规格名（进度接着记），新加的另起 pool2-* 从 12-01 补。"""
    m = pool_meta(path)
    return m.get('v1') if m else None


# B13（2026-12-15 用户定）：利率补到 2016 年起、79 只里股票与 ETF 的分红与拆股（thetadatadx 0.11.0 新接口）。
# 不是 thetadl 调用，是一个占位批：cloud.py 走到它时起 refdata.py 一次下完（约 150 个小请求），结果汇总存本目录 ref.json
# （不入库；bucket _meta/ref/ref.json 是正本，cloud.py 每轮开跑先拉回）；有汇总就不再排这一批。
REF_FILE = Path(__file__).resolve().with_name('ref.json')
REF_STEP = '@ref'
SCRIPT_STEPS = (POOL_STEP, REF_STEP, '@dec')


def b13(path: Path = REF_FILE) -> list[tuple[str, str, list[str]]]:
    return [] if path.exists() else [('B13', 'B13', [REF_STEP])]


def is_script(args: list[str]) -> bool:
    """占位批（B11-0 排名单、B13 参考数据、B15 补 12 月）：由 cloud.py 起脚本，不是 thetadl 调用。"""
    return bool(args) and args[0] in SCRIPT_STEPS


DEC = ['--start', '2026-12-01', '--end', '2026-12-31']   # B15：全部规格补 2026-12（2026-12-17 用户定）


def b14(pool: list[str] | None) -> list[tuple[str, str, list[str]]]:
    """B14（2026-12-17 用户定）：B11 新增标的的 Greeks EOD（dte120，与它们的 EOD / OI 同规格），按年一批、从新到旧。
    服务端全链只收单日请求，逐日下：约 990 只 × 11 年，请求数是 B10 的十几倍。没有名单时不排（B11-0 先排名单）。"""
    if pool is None:
        return []
    syms = [s for s in pool if s not in ALL79]
    return [(f'B14-{y}', 'B14', ['option-greeks-eod', *dte(syms, 120), *TS, *year_nov(y)]) for y in NEW_YEARS]


def dec_specs(pool: list[str] | None) -> list[tuple[str, list[str]]]:
    """B15 的各项规格（名, thetadl 参数），区间是整个 12 月：取各档升级后的规格（EOD / OI dte3650、其余 46 只 1 分钟 dte45、
    Greeks EOD），有名单时加新增标的的 EOD、OI、Greeks EOD。dec.py 下载时把区间换成这一次要下的日子、加 --partial。"""
    rows = [('trade-quote', ['option-trade-quote', *[f'{s}:all' for s in ALL79], *W, *TS, *DEC]),
            *[(f'1s-{g}', ['option-quote-band', *dte(syms, 10), *band, *TS, *DEC]) for g, syms, band in B6_GROUPS],
            ('1m-45w', ['option-quote', *dte(Q45 + G4, 45), *W, *TS, *DEC]),
            ('1m-46', ['option-quote', *dte(REST46, 45), *TS, *DEC]),
            ('eod', ['option-eod', *dte(ALL79, FULL), *TS, *DEC]),
            ('oi', ['option-oi', *dte(ALL79, FULL), *TS, *DEC]),
            ('greeks-eod', ['option-greeks-eod', *dte(ALL79, FULL), *TS, *DEC])]
    rows += [('ipo-eod', ['option-eod', *dte(IPO26, FULL), *TS, *DEC]),          # B16 的两只（2026-12-19 加）
             ('ipo-oi', ['option-oi', *dte(IPO26, FULL), *TS, *DEC]),
             ('ipo-greeks-eod', ['option-greeks-eod', *dte(IPO26, FULL), *TS, *DEC]),
             ('ipo-1m', ['option-quote', *dte(IPO26, 45), *W, *TS, *DEC]),
             ('ipo-tq', ['option-trade-quote', *[f'{s}:all' for s in IPO26], *W, *TS, *DEC])]
    if pool is not None:
        syms = [s for s in pool if s not in ALL79]
        v1 = pool_v1()
        # 新加的另起规格名（12-19 先用过 pool2-* 给 2,765 只补了 12 月 EOD / OI，那份留在 partial/ 不删），从 12-01 补
        groups = [('pool', syms)] if v1 is None else [('pool', [s for s in syms if s in set(v1)]),
                                                      ('long13', [s for s in syms if s not in set(v1)])]
        for tag, g in groups:
            if g:
                rows += [(f'{tag}-eod', ['option-eod', *dte(g, 120), *TS, *DEC]),
                         (f'{tag}-oi', ['option-oi', *dte(g, 120), *TS, *DEC]),
                         (f'{tag}-greeks-eod', ['option-greeks-eod', *dte(g, 120), *TS, *DEC])]
    return rows


# B15（2026-12-17 用户定：订阅 12 月底停，等不到 12 月走完）：一个占位批，cloud.py 走到时起 dec.py，把 12 月已经走完、
# 还没下的日子按 dec_specs 全部规格下成月内短块（thetadl --partial），写 bucket partial/2026-12/<起止日>/，不进主数据。
# 下到哪天记在本目录 dec.json（不入库；bucket _meta/partial/dec.json 是正本，cloud.py 每轮开跑先拉回）。每轮都排，
# 没有新的完整交易日时 dec.py 什么都不下、直接算完成；12-31 下进来以后不再排。
DEC_FILE = Path(__file__).resolve().with_name('dec.json')
DEC_STEP = '@dec'
DEC_LAST = '2026-12-31'


def dec_state(path: Path = DEC_FILE) -> dict:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def dec_through(path: Path = DEC_FILE) -> str | None:
    return dec_state(path).get('through')


def b15(path: Path = DEC_FILE) -> list[tuple[str, str, list[str]]]:
    """12-31 下进来，或 dec.py 记了 ended（ThetaData 明确拒绝访问 = 订阅已停）就不再排 B15。"""
    s = dec_state(path)
    return [] if s.get('ended') or (s.get('through') or '') >= DEC_LAST else [('B15', 'B15', [DEC_STEP])]


def b11(pool: list[str] | None) -> list[tuple[str, str, list[str]]]:
    """B11 的批：没有名单时是排名单的占位批；有名单时 EOD、OI 各按年一批（dte120，与 79 只原有的 EOD / OI 同规格）。"""
    if pool is None:
        return [('B11-0', 'B11', [POOL_STEP])]
    syms = [s for s in pool if s not in ALL79]
    return [*[(f'B11-1-{y}', 'B11', ['option-eod', *dte(syms, 120), *TS, *year_nov(y)]) for y in NEW_YEARS],
            *[(f'B11-2-{y}', 'B11', ['option-oi', *dte(syms, 120), *TS, *year_nov(y)]) for y in NEW_YEARS]]


# B16（2026-12-19 用户问）：2026 年新上市、期权很活跃的 SpaceX（SPCX，2026-06-12 上 Nasdaq，06-16 起有期权）和
# Anthropic（ANT，2026-11-19 上 Nasdaq，11-23 起有期权）。不在 79 只里；扩池名单按每年 6 月第二个周三排，
# 2026 年是 06-10，两只都还没上市，所以也不在 B11。从上市月下到 2026-11（月初到上市前那几天服务端回无数据），
# 规格对齐 G4 高频个股：EOD / OI / Greeks EOD 全链 dte3650、1 分钟 NBBO dte45 09:30–16:15、trade_quote 不限到期日。
# 12 月由 B15 的 dec_specs 一并补。上市日记在 thetadl.TICKER_SPANS，上市前的整月不请求。
IPO26 = ['SPCX', 'ANT']
IPO26_SPAN = ['--start', '2026-06-01', '--end', '2026-11-30']


def b16() -> list[tuple[str, str, list[str]]]:
    return [('B16-1', 'B16', ['option-eod', *dte(IPO26, FULL), *TS, *IPO26_SPAN]),
            ('B16-2', 'B16', ['option-oi', *dte(IPO26, FULL), *TS, *IPO26_SPAN]),
            ('B16-3', 'B16', ['option-greeks-eod', *dte(IPO26, FULL), *TS, *IPO26_SPAN]),
            ('B16-4', 'B16', ['option-quote', *dte(IPO26, 45), *W, *TS, *IPO26_SPAN]),
            ('B16-5', 'B16', ['option-trade-quote', *[f'{s}:all' for s in IPO26], *W, *TS, *IPO26_SPAN])]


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
    # B2：原 1 秒 QQQ、SPXW 2022-11 起与 tick 2024-06 一月，2026-12-03 由 B6 全段取代、tick 不下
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
    # B4：trade_quote（B4-2）；原 1 秒批次（B4-1、B4-3–7）2026-12-03 由 B6 取代
    # trade_quote：QQQ + G3 + G4 + FB 不限到期日（SYM:all；QQQ / SPY / IWM 原 dte10 由此重下）；SPXW 已有 dte10 不动；
    # NDXP、SMH、TQQQ 不在官方名单，保持 dte10
    ('B4-2', 'B4', ['option-trade-quote', *[f'{s}:all' for s in ['QQQ', *G3, *G4, 'FB']], *dte(['NDXP', 'SMH', 'TQQQ'], 10),
                    *W, *TS, *S16, *NEW]),
    # B7（2026-12-08 用户定，排在 B6 剩下的 NDXP 之前）：全部现有规格补 2026-11 一个月（当前制度干净样本外的起点，IB3 U5）。
    # G4 的 1 分钟这个月收到 16:15（交易所 2026-10-19 起延长时段）。trade_quote 一律不限到期日（含 B8 要升级的 4 只）。
    # EOD / OI 放最后：并进 2026 年文件后远端会留下旧的 202601-202610 年文件（同步只增不删），要另行核对后删。
    ('B7-1', 'B7', ['option-trade-quote', *[f'{s}:all' for s in ALL79], *W, *TS, *NOV]),
    *[(f'B7-1S-{g}', 'B7', ['option-quote-band', *dte(syms, 10), *band, *TS, *NOV]) for g, syms, band in B6_GROUPS],
    ('B7-2', 'B7', ['option-quote', *dte(Q45 + G4, 45), *W, *TS, *NOV]),
    ('B7-3', 'B7', ['option-quote', *dte(REST46, 10), *TS, *NOV]),
    ('B7-4', 'B7', ['option-eod', *dte(ALL79, 120), *TS, *NOV]),
    ('B7-5', 'B7', ['option-oi', *dte(ALL79, 120), *TS, *NOV]),
    # B6：1 秒现价带全段 2016-01 → 2026-10（2026-12-03 用户定，不下 tick）；按年拆批、年份从新到旧，按组排优先级：
    # 交易载体 QQQ → SPXW → 信号源 SPY → A 档（IWM + 11 只，META 前段在 FB）→ B 档 → NDXP。上市前的月份由 TICKER_SPANS 跳过。
    *[(f'B6-{g}-{y}', 'B6', ['option-quote-band', *dte(syms, 10), *band, *TS, *year1s(y), *NEW])
      for g, syms, band in B6_GROUPS for y in B6_YEARS],
    # B8（2026-12-08 用户定）：trade_quote 全部 79 只统一成不限到期日，2016-01 → 2026-10（2026-11 在 B7-1）。
    # B8-1 = 原 dte10 的 SPXW、NDXP、SMH、TQQQ 整段重下 + 6 只指数新下；B8-2 = G6 其余 18 只 + G7 26 只新下。
    # 重下完 4 只的 dte10 旧文件成了子集，抽样核对、用户确认后再删。
    ('B8-1', 'B8', ['option-trade-quote', *[f'{s}:all' for s in TQ_UP + TQ_IDX], *W, *TS, *S16, *NEW]),
    ('B8-2', 'B8', ['option-trade-quote', *[f'{s}:all' for s in TQ_REST], *W, *TS, *S16, *NEW]),
    # B9（2026-12-13 用户定）：79 只 EOD、OI 全链（到期上限 120 天 → 3650 天，含全部长期期权），2016-01 → 2026-11，按年一批。
    # 规格不同（dte3650 与 dte120），prune_superseded 不会动旧的 dte120 文件；新文件核对后旧文件成子集，删前另问用户。
    *[(f'B9-1-{y}', 'B9', ['option-eod', *dte(ALL79, FULL), *TS, *year_nov(y)]) for y in NEW_YEARS],
    *[(f'B9-2-{y}', 'B9', ['option-oi', *dte(ALL79, FULL), *TS, *year_nov(y)]) for y in NEW_YEARS],
    # B10（2026-12-13 用户定）：79 只 Greeks EOD（一到三阶全部 Greeks、IV、标的价、当天 OHLC 与收盘 NBBO），全部到期日，
    # 2016-01 → 2026-11，按年一批。服务端全链只收单日请求：逐日下、按月成文件（option_greeks_eod，按月分区）。
    *[(f'B10-{y}', 'B10', ['option-greeks-eod', *dte(ALL79, FULL), *TS, *year_nov(y)]) for y in NEW_YEARS],
    # 2026-12-19 起 B15、B16 排在 B11 前：每轮先补 12 月新走完的日子（订阅哪天停不知道，12 月数据先落袋），
    # 再下 SpaceX、Anthropic，然后才是扩大后的 B11 / B14（量大，要好几天）
    *b15(),
    *b16(),
    *[b for b in b11(load_pool()) if not b[0].startswith('B11-2-')],
    # B13 排在 B11 的 EOD 之后、OI 之前：不打断正在下的 B11 EOD，小请求先做完好看能不能拿到
    *b13(),
    *[b for b in b11(load_pool()) if b[0].startswith('B11-2-')],
    # B12（2026-12-13 用户定）：其余 46 只 1 分钟 NBBO dte10 → dte45（09:30–16:00），2016-01 → 2026-11，按年一批。
    # 是现有 dte10（SOXL 2016–19 的 dte30）的超集；时间不够先砍它。
    *[(f'B12-{y}', 'B12', ['option-quote', *dte(REST46, 45), *TS, *year_nov(y), *NEW]) for y in NEW_YEARS],
    # B14（2026-12-17 用户定）：B11 新增标的的 Greeks EOD
    *b14(load_pool()),
]

# B5：从 bucket 拉 2020–26 旧文件 → `python download/convert.py` 就地转原生格式 → 按文件夹同步。转换脚本由别人写，此处占位。
B5: list[tuple[str, str, list[str]]] = []

# 暂停的批：队列默认跳过（run.select），--only 点名照样能跑。2026-12-03 用户定：1 秒现价带全段下（B6），不下 tick，
# 暂停名单清空（原 2026-12-01 暂停的 B2-1/2/3、B4-1/3–7 已由 B6 取代或删掉，见
# .agents/notes/implemented/process/2026-12-03-theta-1s-full-span-b6.md）。
PAUSED: set[str] = set()

TIERS = sorted({t for _, t, _ in BATCHES})

assert len(ORIG66) == 66 and len(REST61) == 61 and len(REST_INDEX) == 3 and len(REST_EQ) == 58
assert set(G3 + G4) <= set(ETF + STOCK + ADDED) and len(G3) == 4 and len(G4) == 19
assert len(ALL79) == len(set(ALL79)) == 79 and len(Q45) == 13 and len(REST46) == 46
assert len(TQ_REST) == 44 and set(TQ_UP + TQ_IDX + TQ_REST) | {'QQQ', 'FB', *G3, *G4} == set(ALL79)
assert len({b for b, _, _ in BATCHES}) == len(BATCHES), '批名重复'
assert len(REST46) == 46 and 'FB' not in REST46
assert PAUSED <= {b for b, _, _ in BATCHES}, '暂停名单里有不存在的批'


def main():
    for name, tier, args in BATCHES:
        print(f'{name:6} {tier}  thetadl {" ".join(args)}')
    counts = {t: sum(1 for _, x, _ in BATCHES if x == t) for t in TIERS}
    print(f'共 {len(BATCHES)} 批：' + '，'.join(f'{t} {n}' for t, n in counts.items()))


if __name__ == '__main__':
    main()
