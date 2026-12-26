"""Greeks EOD 重算（2026-12-25）：官方 Greeks EOD 当天收盘买卖价为 0、IV 与 Greeks 算不出的合约，用另存补上的收盘报价重算。
只在能和官方逐值对上时才收，不请求 ThetaData。

做法（每个 标的·月 一组）：
  1. 目标行：官方 Greeks EOD 里 bid、ask 都是 0（IV 多为 0 或 iv_error 大）的合约·日，而且 rebuilt/option_eod/ 下这只这个月的
     closequote / preclose / refix / refix2 文件里有这个合约·日的报价（bid、ask > 0）。
  2. 对照日：同一个月（不够再往前一个月）官方 Greeks EOD 正常的日子（bid、ask > 0 且官方 IV > 0 的行最多的一天）。
     在对照日上用官方 bid / ask、官方 underlying_price 找利率 r（0–8%，步长 0.01%）和到期时间口径（按 ms_of_day 或 underlying_ms_of_day），
     再逐列和官方四位小数比；一致率 ≥ MIN_MATCH 的列才算得出来。IV 和 delta 都不达标就整组不收。
  3. 目标行按对照日定下的口径重算，只写达标的列（其余列留空），标的价用官方 Greeks EOD 当天的 underlying_price。
另存 rebuilt/option_greeks_eod/underlying=S/year=Y/S_greekseod_rebuilt_YYYYMM.parquet（带 quote_source、quote_time），
旁边 .json 写对照日、r、口径、逐列一致率、收了哪些列。官方文件不改。"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timedelta

import repair
import eod_quote_fill as E
import phase_o as O

R, T = repair.R, repair.T
PROG = '_meta/repair/greeks_rebuild_progress.json'
WORK = repair.WORK / 'greeks_rebuild'
MIN_MATCH = 0.99
YEAR_MS = 365 * 24 * 3600 * 1000
FIRST = ('delta', 'theta', 'vega', 'rho', 'epsilon', 'lambda', 'implied_volatility')
SECOND = ('gamma', 'vanna', 'charm', 'vomma', 'veta', 'd1', 'd2')
COLS = FIRST + SECOND
QUOTE_KINDS = ('closequote', 'preclose', 'refix2', 'refix')


def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _npdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def bs(S, K, Tm, r, v, call):
    """价格与 Greeks（theta、charm 按每天；vega、rho、epsilon、veta 按 1.0 变化，veta 按每天）。"""
    if Tm <= 0 or v <= 0 or S <= 0 or K <= 0:
        return None
    sq = math.sqrt(Tm)
    d1 = (math.log(S / K) + (r + v * v / 2) * Tm) / (v * sq)
    d2 = d1 - v * sq
    disc = math.exp(-r * Tm)
    nd1 = _npdf(d1)
    if call:
        price = S * _ncdf(d1) - K * disc * _ncdf(d2)
        delta = _ncdf(d1)
        rho = K * Tm * disc * _ncdf(d2)
        theta = (-S * nd1 * v / (2 * sq) - r * K * disc * _ncdf(d2)) / 365
        eps = -S * Tm * _ncdf(d1)
    else:
        price = K * disc * _ncdf(-d2) - S * _ncdf(-d1)
        delta = _ncdf(d1) - 1
        rho = -K * Tm * disc * _ncdf(-d2)
        theta = (-S * nd1 * v / (2 * sq) + r * K * disc * _ncdf(-d2)) / 365
        eps = S * Tm * _ncdf(-d1)
    vega = S * nd1 * sq
    gamma = nd1 / (S * v * sq)
    vanna = -nd1 * d2 / v
    charm = -nd1 * (2 * r * Tm - d2 * v * sq) / (2 * Tm * v * sq) / 365
    vomma = vega * d1 * d2 / v
    veta = -S * nd1 * sq * (r * d1 / (v * sq) - (1 + d1 * d2) / (2 * Tm)) / 365
    lam = delta * S / price if price > 0 else 0.0
    return dict(price=price, delta=delta, theta=theta, vega=vega, rho=rho, epsilon=eps, gamma=gamma, vanna=vanna,
                charm=charm, vomma=vomma, veta=veta, d1=d1, d2=d2, **{'lambda': lam})


def iv(mid, S, K, Tm, r, call, tol=1e-7):
    lo, hi = 1e-4, 5.0
    try:
        f = lambda v: bs(S, K, Tm, r, v, call)['price'] - mid       # noqa: E731
        if f(lo) > 0 or f(hi) < 0:
            return None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    for _ in range(100):
        m = (lo + hi) / 2
        if f(m) > 0:
            hi = m
        else:
            lo = m
        if hi - lo < tol:
            break
    return (lo + hi) / 2


def tau(exp_int, day_int, ms):
    e = datetime.strptime(str(exp_int), '%Y%m%d').replace(hour=16)
    d = datetime.strptime(str(day_int), '%Y%m%d') + timedelta(milliseconds=int(ms or 0))
    return max((e - d).total_seconds() * 1000, 0) / YEAR_MS


def same(a, b, nd=4):
    if a is None or b is None:
        return False
    return abs(a - b) <= 0.5 * 10 ** -nd + 1e-12


def compute(x, r, tcol):
    if x['bid'] <= 0 or x['ask'] <= 0 or x['underlying_price'] <= 0:
        return None
    Tm = tau(x['expiration'], x['date'], x[tcol])
    call = x['right'] == 'C'
    v = iv((x['bid'] + x['ask']) / 2, x['underlying_price'], x['strike'], Tm, r, call)
    if v is None:
        return None
    g = bs(x['underlying_price'], x['strike'], Tm, r, v, call)
    if g is None:
        return None
    g['implied_volatility'] = v
    return g


def calibrate(rows):
    """用官方 bid / ask 中间价反推 IV，找让 IV 与 delta 同时和官方四位小数一致最多的 (r, 时间口径)。
    官方 IV 只存四位小数，直接代回去会有舍入误差，所以不用它。"""
    best = (0.0, 'ms_of_day', -1.0)
    sample = [x for x in rows if x['implied_volatility'] > 0 and x['bid'] > 0 and x['ask'] > 0 and x['underlying_price'] > 0][:120]

    def score(r, tcol):
        ok = n = 0
        for x in sample:
            g = compute(x, r, tcol)
            n += 1
            ok += g is not None and same(g['implied_volatility'], x['implied_volatility']) and same(g['delta'], x['delta'])
        return ok / n if n else -1.0
    for tcol in ('ms_of_day', 'underlying_ms_of_day'):          # 先粗（0.25%）后细（0.01%），再到 0.001%
        r0 = max(((i / 400, score(i / 400, tcol)) for i in range(0, 33)), key=lambda t: t[1])[0]
        r1 = max(((r0 + j / 10000, score(r0 + j / 10000, tcol)) for j in range(-25, 26) if r0 + j / 10000 >= 0), key=lambda t: t[1])[0]
        r2, sc = max(((r1 + j / 100000, score(r1 + j / 100000, tcol)) for j in range(-10, 11) if r1 + j / 100000 >= 0), key=lambda t: t[1])
        if sc > best[2]:
            best = (round(r2, 6), tcol, sc)
    return best


def validate(rows, r, tcol):
    ok = {c: 0 for c in COLS}
    n = 0
    for x in rows:
        if x['implied_volatility'] <= 0 or x['bid'] <= 0 or x['ask'] <= 0:
            continue
        g = compute(x, r, tcol)
        n += 1
        if g is None:
            continue
        for c in COLS:
            ok[c] += same(g[c], x[c])
    return {c: round(ok[c] / n, 4) if n else 0.0 for c in COLS}, n


def run(api, log=print, deadline_s: float = 900) -> dict | None:
    import polars as pl
    t0 = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    st = E._load(api, PROG, {})
    if st.get('done'):
        return None
    reb = sorted(it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{E.PREFIX}/option_eod/', recursive=True)
                 if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet'))
    groups = {}
    for pth in reb:
        nm = pth.rsplit('/', 1)[1][:-len('.parquet')]
        sym = pth.split('underlying=', 1)[1].split('/', 1)[0]
        for kind in QUOTE_KINDS:
            tag = f'{sym}_eod_{kind}_'
            if nm.startswith(tag):
                ym = nm[len(tag):len(tag) + 6]
                if ym.isdigit():
                    groups.setdefault((sym, int(ym)), []).append(pth)
                break
    ge = E._list(api, 'option_greeks_eod')
    res = st.setdefault('groups', {})
    for (sym, ym), qfiles in sorted(groups.items()):
        k = f'{sym}|{ym}'
        if k in res:
            continue
        if time.time() - t0 > deadline_s:
            E._save(api, PROG, st)
            return dict(done=False)
        rec = dict(sym=sym, month=ym, quote_files=[p.rsplit('/', 1)[1] for p in qfiles])
        try:
            y, m = ym // 100, ym % 100
            cands = []
            for r_ in ge:
                if f'underlying={sym}/' not in r_ or f'year={y}/' not in r_:
                    continue
                p_ = T._parse_name(sym, r_.rsplit('/', 1)[1][:-len('.parquet')])
                if p_ and p_[0] == 'option-greeks-eod' and p_[2][0].year * 100 + p_[2][0].month <= ym <= p_[2][1].year * 100 + p_[2][1].month:
                    cands.append((int(p_[1].get('max_dte') or 0), r_))
            if not cands:
                rec['status'] = '没有这个月的 Greeks EOD 文件'
                res[k] = rec
                continue
            rel = max(cands)[1]
            g = O._read(api, rel).filter((pl.col('date') // 100) == ym)
            qs = []
            for pth in qfiles:
                x = pl.read_parquet(E._dl(api, pth, WORK / 'q' / pth))
                for c, dt in (('quote_time', pl.String), ('source', pl.String)):
                    if c not in x.columns:
                        x = x.with_columns(pl.lit(None, dtype=dt).alias(c))
                qs.append(x.select(*E.KEYS, 'bid', 'ask', pl.col('quote_time').cast(pl.String), pl.col('source').cast(pl.String)))
            q = pl.concat(qs, how='vertical_relaxed').filter((pl.col('bid') > 0) & (pl.col('ask') > 0)).unique(subset=E.KEYS, keep='first')
            q = q.with_columns([pl.col(c).cast(g.schema[c]) for c in E.KEYS])
            tgt = g.filter((pl.col('bid') == 0) & (pl.col('ask') == 0)).join(
                q.rename({'bid': 'qbid', 'ask': 'qask'}), on=E.KEYS, how='inner')
            rec['targets'] = tgt.height
            if not tgt.height:
                rec['status'] = '没有能重算的合约·日（报价补上的合约在 Greeks EOD 里本来就有报价，或对不上）'
                res[k] = rec
                continue
            good = g.filter((pl.col('bid') > 0) & (pl.col('ask') > 0) & (pl.col('implied_volatility') > 0))
            if good.height < 50:
                prev_rel = None
                py, pm = (y, m - 1) if m > 1 else (y - 1, 12)
                for r_ in ge:
                    if f'underlying={sym}/' in r_ and f'year={py}/' in r_:
                        p_ = T._parse_name(sym, r_.rsplit('/', 1)[1][:-len('.parquet')])
                        if p_ and p_[2][0].year * 100 + p_[2][0].month <= py * 100 + pm <= p_[2][1].year * 100 + p_[2][1].month:
                            prev_rel = r_
                if prev_rel:
                    gp = O._read(api, prev_rel).filter((pl.col('date') // 100) == py * 100 + pm)
                    good = gp.filter((pl.col('bid') > 0) & (pl.col('ask') > 0) & (pl.col('implied_volatility') > 0))
            if good.height < 50:
                rec['status'] = '找不到官方 Greeks 正常的对照日，不重算'
                res[k] = rec
                continue
            cd = good.group_by('date').len().sort('len', descending=True)['date'][0]
            crow = good.filter(pl.col('date') == cd).to_dicts()
            r, tcol, cal = calibrate(crow)
            val, n = validate(crow[:600], r, tcol)
            okc = [c for c in COLS if val[c] >= MIN_MATCH]
            rec.update(check_day=cd, r=r, tcol=tcol, calib=round(cal, 4), validate=val, validate_rows=n, cols_ok=okc)
            if 'implied_volatility' not in okc and 'delta' not in okc:
                rec['status'] = 'IV 和 delta 都对不上官方，不收'
                res[k] = rec
                log('PHASEP Greeks 重算 ' + json.dumps(rec, ensure_ascii=False, default=str)[:900])
                continue
            out = []
            for x in tgt.to_dicts():
                xx = dict(x, bid=x['qbid'], ask=x['qask'])
                gg = compute(xx, r, tcol)
                if gg is None:
                    continue
                row = {c: x[c] for c in E.KEYS}
                row.update(symbol=sym, bid=x['qbid'], ask=x['qask'], underlying_price=x['underlying_price'],
                           quote_source=x['source'], quote_time=x['quote_time'])
                row.update({c: (gg[c] if c in okc else None) for c in COLS})
                out.append(row)
            rec['rebuilt'] = len(out)
            if not out:
                rec['status'] = '目标合约都算不出 IV（报价在无套利范围外）'
            else:
                df = pl.DataFrame(out)
                rrel = f'option_greeks_eod/underlying={sym}/year={y}/{sym}_greekseod_rebuilt_{ym}.parquet'
                p = WORK / 'out' / rrel
                p.parent.mkdir(parents=True, exist_ok=True)
                df.write_parquet(p, compression='zstd', compression_level=19)
                pj = p.parent / (p.name + '.json')
                pj.write_text(json.dumps(dict(
                    note='官方 Greeks EOD 这些合约·日收盘买卖价为 0、IV 与 Greeks 算不出；本文件用另存补上的收盘报价（quote_source / quote_time）、'
                         '官方当天 underlying_price，按 Black-Scholes（股息 0）重算。只写在对照日上和官方四位小数一致率达标的列，其余列为空。官方文件未改动。',
                    official_file=f'{R.REMOTE}/{rel}', check_day=cd, r=r, time_column=tcol, validate=val, cols_ok=okc,
                    min_match=MIN_MATCH, rows=df.height, created=E._now()), ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                nn = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', WORK / 'chk' / rrel)).height
                (WORK / 'chk' / rrel).unlink(missing_ok=True)
                p.unlink(missing_ok=True)
                rec.update(file=f'{E.PREFIX}/{rrel}', status=f'已重算 {df.height} 行' if nn == df.height else f'读回不一致 {nn}')
            (O.WORK / 'f' / rel).unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        if not str(rec.get('status', '')).startswith('出错'):
            res[k] = rec
        log('PHASEP Greeks 重算 ' + json.dumps(rec, ensure_ascii=False, default=str)[:900])
        E._save(api, PROG, st)
    st['done'] = E._now()
    E._save(api, PROG, st)
    return dict(done=True, md=md(st))


def md(st) -> str:
    from collections import Counter
    g = st.get('groups', {})
    c = Counter(str(v.get('status', ''))[:14] for v in g.values())
    rows = sum(v.get('rebuilt', 0) for v in g.values() if str(v.get('status', '')).startswith('已重算'))
    cols = Counter(c_ for v in g.values() if str(v.get('status', '')).startswith('已重算') for c_ in v.get('cols_ok', []))
    return (f"- Greeks EOD 重算（只用另存补上的收盘报价，和官方对照达标的列才收）：{len(g)} 个标的·月："
            + '；'.join(f'{k} {n} 个' for k, n in c.most_common()) + f"；重算 {rows} 行；各列收了几个月：{dict(cols)}")


DUMP = (('SPX', 202106, 20210601), ('SPXW', 202107, None), ('OEX', 202108, None), ('XSP', 202101, None),
        ('AMJ', 202401, 20240102), ('DWAC', 202112, 20211209), ('VIX', 202103, None))
DUMP_COLS = ('date', 'expiration', 'strike', 'right', 'ms_of_day', 'underlying_ms_of_day', 'underlying_price', 'bid', 'ask',
             'close', 'implied_volatility', 'iv_error', 'delta', 'gamma', 'vega', 'theta', 'rho', 'epsilon', 'lambda', 'd1', 'd2')


def dump(api, log=print) -> dict:
    """只读：把几个标的·月对照日的官方 Greeks EOD 行抽 40 行写进日志，离线找 ThetaData 的计算口径（对不上的原因）。"""
    import polars as pl
    st = E._load(api, PROG, {})
    ge = E._list(api, 'option_greeks_eod')
    out = {}
    for sym, ym, cd in DUMP:
        try:
            cd = cd or (st.get('groups', {}).get(f'{sym}|{ym}', {}) or {}).get('check_day')
            y = ym // 100
            cands = []
            for r_ in ge:
                if f'underlying={sym}/' not in r_ or f'year={y}/' not in r_:
                    continue
                p_ = T._parse_name(sym, r_.rsplit('/', 1)[1][:-len('.parquet')])
                if p_ and p_[0] == 'option-greeks-eod' and p_[2][0].year * 100 + p_[2][0].month <= ym <= p_[2][1].year * 100 + p_[2][1].month:
                    cands.append((int(p_[1].get('max_dte') or 0), r_))
            if not cands:
                out[f'{sym}|{ym}'] = '没有文件'
                continue
            rel = max(cands)[1]
            g = O._read(api, rel).filter((pl.col('date') // 100) == ym)
            good = g.filter((pl.col('bid') > 0) & (pl.col('ask') > 0) & (pl.col('implied_volatility') > 0))
            if cd is None and good.height:
                cd = good.group_by('date').len().sort('len', descending=True)['date'][0]
            d = good.filter(pl.col('date') == cd).sort(['expiration', 'strike', 'right'])
            n = d.height
            idx = sorted({int(i * (n - 1) / 39) for i in range(40)}) if n else []
            rows = d[idx].select([c for c in DUMP_COLS if c in d.columns]).to_dicts()
            out[f'{sym}|{ym}'] = dict(file=rel, check_day=cd, rows=len(rows))
            for i in range(0, len(rows), 10):
                log('PHASEP Greeks 样本 ' + json.dumps(dict(k=f'{sym}|{ym}', rows=rows[i:i + 10]), default=str))
            (O.WORK / 'f' / rel).unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001
            out[f'{sym}|{ym}'] = f'出错 {type(e).__name__}: {str(e)[:120]}'
    log('PHASEP Greeks 样本完 ' + json.dumps(out, ensure_ascii=False, default=str))
    return out
