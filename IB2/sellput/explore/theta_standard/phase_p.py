"""第三批（2026-12-24 数据核查线程读过原文件后改过的清单，协调线程转来）。订阅到期前做；先把要订阅的重新请求全部做完，再逐笔还原。

1. RUT 2026-02-09 / 02-10 全部合约、RUTW 02-10 全部 call、RUTW 02-09 几乎全部 call：1 分钟报价整天 bid / ask 为 0（put 正常）。
2. SPX、SPXW、VIX 2022-02-22 09:30–11:36：1 分钟报价是 0（SPXW 约 430 个合约除外），逐笔成交几乎没有，EOD 却有很多合约在这段成交。
   重新请求当天官方 1 分钟和逐笔成交（option_trade_quote）。
3. ARKK 2026-08-24 1 分钟报价：482 个合约，比前后几天少约 114 个，缺的里有 54 个当天有成交。
4. 拆股、分红调整日核心标的盘中整天没数据（1 分钟、逐笔成交、有的话 1 秒）：日线在加数字的调整代码下找到过，盘中没去找。
   用调整代码（只认 标的+数字）按原文件规格请求那天，和官方前后交易日比连续性（同 remapped 核对），对的存 remapped/<原文件路径>。

1–3 的流程是 phase_o._zero_fix_one：先整天重新请求官方，要补的合约有报价了只存这些行到 refetched/；还是没有的逐笔还原
（抽 3 个正常合约对照，达标才做），每 250 个合约一个文件存 rebuilt/、读回；逐笔也没有的登记已知故障。官方文件都不改。
进度在 bucket _meta/repair/phase_p_progress.json，可以跨轮接着做；做完写 done。
"""
from __future__ import annotations

import json
import re
import time
from datetime import date

import repair
import eod_quote_fill as E
import phase_o as O

R, T = repair.R, repair.T
PROG = '_meta/repair/phase_p_progress.json'
WORK = repair.WORK / 'phase_p'

ZERO = [('RUT', 20260209), ('RUT', 20260210), ('RUTW', 20260209), ('RUTW', 20260210)]
# 窗口到 11:35（含）：报价正好从 11:36 恢复，含 11:36 时每个合约都有一个非 0 值，全被当成正常（2026-12-24 逻辑核查线程指出）
WIN_DAY, WIN, WIN_SYMS = 20220222, ('0930', '1135'), ['SPX', 'SPXW', 'VIX']
MISS = [('ARKK', 20260824)]
# 2026-12-24 盘点线程把旧规格（dte10）文件的行并进了 dte45 宽文件：这些天 10 天内到期的有了，11–45 天到期的可能仍缺。
# 按合约判断（EOD 当天有、1 分钟没有），只补缺的合约，另存，不碰刚并进去的行。2024-06-21 那 12 只 repair 记录里是 still。
MISS += [(s_, 20240621) for s_ in ('BA', 'COST', 'CRWD', 'EWZ', 'MARA', 'NIO', 'PANW', 'SMCI', 'SOFI', 'SQQQ', 'UVXY', 'XBI')]
MISS += [('EWZ', 20200219), ('EWZ', 20220624)] + [(s_, 20200501) for s_ in ('HYG', 'PYPL', 'TQQQ', 'UNH', 'TLT', 'XOM')]
ADJ = [('BABA', 20240613, 'BABA1'), ('BABA', 20250612, 'BABA2'), ('DELL', 20211102, 'DELL1'), ('GME', 20251003, 'GME1'),
       ('MARA', 20190408, 'MARA1'), ('PFE', 20201117, 'PFE1'),
       ('SQQQ', 20170112, 'SQQQ1'), ('SQQQ', 20190524, 'SQQQ1'), ('SQQQ', 20220113, 'SQQQ1'), ('SQQQ', 20241107, 'SQQQ1'),
       ('SQQQ', 20200818, 'SQQQ2'), ('SQQQ', 20251120, 'SQQQ2'), ('TSLL', 20251210, 'TSLL1'), ('USO', 20200429, 'USO1'),
       ('UVXY', 20160725, 'UVXY2'), ('UVXY', 20180918, 'UVXY2'), ('UVXY', 20240411, 'UVXY2'), ('UVXY', 20170112, 'UVXY3'),
       ('UVXY', 20170717, 'UVXY1'), ('UVXY', 20210526, 'UVXY1'), ('UVXY', 20230623, 'UVXY1'), ('UVXY', 20251120, 'UVXY1'),
       ('XLF', 20160919, 'XLF1')]
INTRADAY = ('option-quote', 'option-trade-quote', 'option-quote-band')
K3 = ['expiration', 'strike', 'right']
ADJ_RULE = 'any-side-2026-12-24'
REDO = '2026-12-24b'
REDO2 = '2026-12-24c'      # 也用来让新加的 MISS 条目跑起来（done 去掉就会按清单补没做过的）
REDO3 = '2026-12-25b'
EP = {'option_eod': 'option-eod', 'option_oi': 'option-oi', 'option_greeks_eod': 'option-greeks-eod',
      'option_quote_1m': 'option-quote', 'option_trade_quote': 'option-trade-quote'}      # 窗口改到 11:35 重做 2022-02-22；SQQQ 2022-01-13 官方 1 分钟当天整天为 0，用调整代码重取
ZERO_SHARE = 0.5          # 官方文件当天有行，但整天 bid、ask 都是 0 的合约过半，也当作没有，用调整代码取


def _ms(hhmm: str) -> int:
    return (int(hhmm[:2]) * 3600 + int(hhmm[2:]) * 60) * 1000


def _month_files(files: dict, sym: str, d: int, eps=('option-quote',)) -> list[tuple[str, str, dict]]:
    """这只这个月的文件（不分 call / put、不带行权价范围的），返回 (rel, 端点, 参数)。"""
    out = []
    tagm = f'_{d // 100}'
    for r in files:
        if f'underlying={sym}/' not in r or f'year={d // 10000}/' not in r:
            continue
        stem = r.rsplit('/', 1)[1][:-len('.parquet')]
        if not stem.endswith(tagm) and f'{tagm}-' not in stem:
            continue
        p = T._parse_name(sym, stem)
        if not p or p[0] not in eps:
            continue
        prm = p[1]
        if prm.get('strike_range') or prm.get('right', 'both') != 'both':
            continue
        out.append((r, p[0], prm))
    return out


def _best_1m(files: dict, sym: str, d: int) -> str | None:
    c = [(int(p.get('max_dte') or 0), p.get('interval') == '1m', r) for r, _, p in _month_files(files, sym, d)]
    c = [x for x in c if x[1]]
    return max(c)[2] if c else None


def _window_targets(d: int, win):
    import polars as pl
    a, b = _ms(win[0]), _ms(win[1])

    def f(off):
        day = off.filter((pl.col('date') == d) & pl.col('ms_of_day').is_between(a, b))
        g = day.group_by(K3).agg(pl.col('ask').max().alias('a'), pl.col('bid').max().alias('b'))
        z = g.filter((pl.col('a') == 0) & (pl.col('b') == 0)).select(K3).sort('expiration', 'right', 'strike')
        return g.height, z
    return f


def _missing_targets(api, sym: str, d: int, dte: int, eod_files: dict, info: dict):
    """EOD 当天有、1 分钟当天没有的合约（到期日在 dte 天内）；info 里记 EOD 合约数、其中当天有成交的。"""
    import polars as pl

    def f(off):
        rel = O._best_file(eod_files, 'option_eod', sym, d // 10000, 'option-eod')
        if not rel:
            raise LookupError(f'库里找不到 {sym} {d // 10000} 年的 EOD 文件')
        eod = O._read(api, rel).filter(pl.col('date') == d)
        dd = date(d // 10000, d // 100 % 100, d % 100)
        eod = eod.filter(pl.col('expiration').map_elements(
            lambda e: (date(e // 10000, e // 100 % 100, e % 100) - dd).days <= dte, return_dtype=pl.Boolean))
        have = off.filter(pl.col('date') == d).select(K3).unique()
        miss = eod.join(have, on=K3, how='anti')
        info.update(eod_file=rel, eod_contracts=eod.select(K3).unique().height, have_1m=have.height,
                    missing=miss.select(K3).unique().height,
                    missing_traded=miss.filter(pl.col('volume') > 0).select(K3).unique().height if 'volume' in miss.columns else None)
        return have.height, miss.select(K3).unique().sort('expiration', 'right', 'strike')
    return f


def _fix_list(api, eod_files, files1m):
    """1–3 项：(键, 标的, 日, 文件, 选合约的函数, 时间窗, 文件名标记, 说明)。"""
    out = []
    for sym, d in ZERO:
        rel = _best_1m(files1m, sym, d)
        out.append((f'zero|{sym}|{d}', sym, d, rel, None, None, 'zerofix',
                    '官方 1 分钟文件里这些合约这一天 bid、ask 整天为 0（EOD 当天有报价），重新请求仍为 0；本文件由逐笔报价还原，不是官方汇总值。官方文件未改动。'))
    for sym in WIN_SYMS:
        rel = _best_1m(files1m, sym, WIN_DAY)
        out.append((f'win|{sym}|{WIN_DAY}', sym, WIN_DAY, rel, _window_targets(WIN_DAY, WIN), WIN, 'winfix',
                    f'官方 1 分钟文件里这些合约 {WIN_DAY} {WIN[0]}–{WIN[1]} bid、ask 都是 0，重新请求仍为 0；本文件只有这段时间，由逐笔报价还原，不是官方汇总值。官方文件未改动。'))
    for sym, d in MISS:
        rel = _best_1m(files1m, sym, d)
        out.append((f'miss|{sym}|{d}', sym, d, rel, 'miss', None, 'missfix',
                    '官方 1 分钟文件这一天没有这些合约（EOD 当天有），重新请求也没有；本文件由逐笔报价还原，不是官方汇总值。官方文件未改动。'))
    return out


def _trades_window(api, client, log, st, files, sym):
    """2022-02-22 上午逐笔成交：重新请求当天，09:30–11:36 的成交比已存的多就另存 refetched/。"""
    import polars as pl
    res = st.setdefault('trades', {})
    k = f'{sym}|{WIN_DAY}'
    if k in res and not str(res[k].get('status', '')).startswith('出错'):
        return
    rec = res[k] = dict(sym=sym, day=WIN_DAY)
    try:
        cand = _month_files(files, sym, WIN_DAY, ('option-trade-quote',))
        if not cand:
            rec['status'] = '库里这个月没有逐笔成交文件'
            return
        rel, ep, params = max(cand, key=lambda x: int(x[2].get('max_dte') or 0))
        a, b = _ms(WIN[0]), _ms(WIN[1])
        q = WORK / 'f' / rel
        if not q.exists():
            E._dl(api, f'{R.REMOTE}/{rel}', q)
        have = (pl.scan_parquet(q).filter((pl.col('date') == WIN_DAY) & pl.col('ms_of_day').is_between(a, b))
                .select(pl.len(), pl.col('size').sum()).collect().row(0))
        q.unlink(missing_ok=True)
        dd = date(WIN_DAY // 10000, WIN_DAY // 100 % 100, WIN_DAY % 100)
        lv = T.ENDPOINTS[ep](client, sym, dd, dd, dict(params))
        lw = lv.filter(pl.col('ms_of_day').is_between(a, b))
        rec.update(file=rel, stored_rows=have[0], stored_size=have[1], live_rows=lv.height, live_window_rows=lw.height,
                   live_window_size=int(lw['size'].sum()) if lw.height else 0)
        if lw.height > max(1.2 * have[0], have[0] + 50):
            rec['file_ref'] = O._save_ref(api, lw, 'option_trade_quote', sym, WIN_DAY, 'tq_0930-1136_refetch',
                                          dict(request=f'option_trade_quote {sym} {WIN_DAY} expiration=*', window=WIN,
                                               official_file=f'{R.REMOTE}/{rel}', stored_window_rows=have[0]), log)
            rec['status'] = f'重新请求有 {lw.height} 笔（已存 {have[0]} 笔），已另存 refetched/'
        else:
            rec['status'] = f'重新请求这段也只有 {lw.height} 笔（已存 {have[0]} 笔），登记已知故障'
    except Exception as e:  # noqa: BLE001
        rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
    log('PHASEP 逐笔成交 ' + json.dumps(rec, ensure_ascii=False, default=str))


def _adj_one(api, client, log, st, files, sym, d, root):
    """4 项的一个（标的, 日, 调整代码）：这只这个月的每个盘中文件，那天没有就用调整代码请求，和官方前后交易日比连续性。"""
    import polars as pl
    res = st.setdefault('adj', {})
    k = f'{sym}|{d}|{root}'
    rec = res.setdefault(k, dict(sym=sym, day=d, root=root, files={}))
    if rec.get('status'):
        return
    if re.fullmatch(re.escape(sym) + r'\d+', root) is None:
        rec['status'] = '代码不是 标的+数字 的调整代码，不取'
        return
    try:
        cand = _month_files(files, sym, d, INTRADAY)
        dd = date(d // 10000, d // 100 % 100, d % 100)
        sizes = {r: files[r] for r, _, _ in cand}
        remapped = {it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{O.REMAP}/', recursive=True)
                    if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet.json') and f'underlying={sym}/' in it.path}
        cont = None
        for rel, ep, params in sorted(cand, key=lambda x: (x[1] != 'option-quote', x[0])):
            fr = rec['files'].setdefault(rel, {})
            if fr.get('status'):
                continue
            try:
                days = {int(f'{x:%Y%m%d}') for x in repair.remote_days(rel, sizes[rel])}
            except Exception as e:  # noqa: BLE001
                days = None
                fr['days_err'] = f'{type(e).__name__}: {str(e)[:100]}'
            if days and d in days:
                zs = _zero_share(api, rel, d) if ep == 'option-quote' else None
                fr['official_zero_share'] = zs
                if zs is None or zs < ZERO_SHARE:
                    fr['status'] = '官方文件这天有数据，不用补' + (f'（整天为 0 的合约占 {zs:.0%}）' if zs is not None else '')
                    continue
            mp = f'{O.REMAP}/{rel}.json'
            if mp in remapped:
                try:
                    meta = json.loads(E._dl(api, mp, WORK / 'rm' / mp).read_text(encoding='utf-8'))
                    if any(int(str(x.get('day')).replace('-', '')) == d for x in meta.get('entries', [])):
                        fr['status'] = 'remapped/ 里已经有这天，跳过'
                        continue
                except Exception:  # noqa: BLE001
                    pass
            try:
                df = T.ENDPOINTS[ep](client, root, dd, dd, dict(params))
            except Exception as e:  # noqa: BLE001
                fr['status'] = f'调整代码那天也没有（{T._kind(e)} {type(e).__name__}: {str(e)[:100]}）'
                continue
            if df is None or not df.height:
                fr['status'] = '调整代码那天也没有'
                continue
            fr['rows'] = df.height
            if ep == 'option-quote' or cont is None:      # 连续性：先用 1 分钟比（中间价），没有 1 分钟才用逐笔成交价
                off = O._read(api, rel)
                ds_ = sorted(off['date'].unique().to_list())
                prev = max([x for x in ds_ if x < d], default=None)
                nxt = min([x for x in ds_ if x > d], default=None)
                kind = 'option_trade_quote' if ep == 'option-trade-quote' else 'quote'
                cp = O._cont(df, off.filter(pl.col('date') == prev), kind) if prev else dict(n=0)
                cn = O._cont(df, off.filter(pl.col('date') == nxt), kind) if nxt else dict(n=0)
                (O.WORK / 'f' / rel).unlink(missing_ok=True)
                sides = [c for c in (cp, cn) if c.get('n', 0) >= 5 and c.get('ratio') is not None]
                # 同 remapped 核对：代码是 标的+数字，前后连续或前后都配不上合约（调整后行权价常常变了）都算对；配得上又不连续才不存
                # 有一边接得上就算对：调整那天的合约是前一天旧合约改名，后一天官方代码下已是新合约（2026-12-24 起，原来要两边都接上）
                ok = (not sides) or any(0.67 <= c['ratio'] <= 1.5 for c in sides)
                cont = dict(prev=prev, next=nxt, prev_check=cp, next_check=cn, ok=ok, by=rel,
                            verdict='对' if sides and ok else ('对（前后两天配不上合约，按调整代码认）' if ok else '错：和前后交易日不连续'))
            fr['cont'] = cont
            if not cont['ok']:
                fr['status'] = '和官方前后交易日不连续，不存，登记已知故障'
                continue
            fr['saved'] = _save_remap(api, rel, df, dict(day=d, root=root, rows=df.height, cont=cont,
                                                         source='phase_p 调整代码盘中补取（2026-12-24）'), log)
            fr['status'] = '已存 remapped/' if fr['saved'] else '已取，存或读回失败'
        rec['status'] = '；'.join(f"{r.rsplit('/', 1)[1]}：{v.get('status')}" for r, v in rec['files'].items()) or '这个月库里没有盘中文件'
    except Exception as e:  # noqa: BLE001
        rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
    log('PHASEP 调整代码 ' + json.dumps(rec, ensure_ascii=False, default=str)[:1500])


def _zero_share(api, rel, d) -> float | None:
    """官方 1 分钟文件这一天整天 bid、ask 都是 0 的合约占几成。"""
    import polars as pl
    try:
        off = O._read(api, rel, cols=['date', 'expiration', 'strike', 'right', 'bid', 'ask'])
        g = off.filter(pl.col('date') == d).group_by(K3).agg(pl.col('ask').max().alias('a'), pl.col('bid').max().alias('b'))
        (O.WORK / 'f' / rel).unlink(missing_ok=True)
        return float(((g['a'] == 0) & (g['b'] == 0)).mean()) if g.height else None
    except Exception:  # noqa: BLE001
        return None


def _save_remap(api, rel, df, entry, log) -> bool:
    """存 remapped/<rel>：已经有这个文件就把这天的行接上去（别的日子留着），meta 的 entries 加一条；读回核对行数。"""
    import polars as pl
    path = f'{O.REMAP}/{rel}'
    loc, locj = WORK / 'out' / path, WORK / 'out' / (path + '.json')
    loc.parent.mkdir(parents=True, exist_ok=True)
    meta = dict(note='调整代码（拆股、分红后加数字的代码）取来的官方原样数据；官方文件这一天没有。官方文件未改动。', entries=[])
    old = None
    try:
        E._dl(api, path, loc)
        old = pl.read_parquet(loc)
        meta = json.loads(E._dl(api, path + '.json', locj).read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001
        old = None
    if old is not None:
        old = old.filter(pl.col('date') != entry['day'])
        df = pl.concat([old, df], how='diagonal_relaxed')
    meta.setdefault('entries', []).append({**entry, 'created': E._now()})
    df.write_parquet(loc, compression='zstd', compression_level=19)
    locj.write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(loc), path), (str(locj), path + '.json')])
    chk = WORK / 'chk' / path
    n = pl.read_parquet(E._dl(api, path, chk)).height
    chk.unlink(missing_ok=True)
    loc.unlink(missing_ok=True)
    log(f'PHASEP 存 {path} {df.height} 行，读回 {"一致" if n == df.height else f"不一致 {n}"}')
    return n == df.height


def _trading_days_near(d: int, n: int = 3) -> tuple[list[int], list[int]]:
    """d 前后各 n 个工作日（不管假日，只用来探新上市 / 退市）。"""
    from datetime import timedelta
    dd = date(d // 10000, d // 100 % 100, d % 100)
    before, after, k = [], [], 1
    while len(before) < n or len(after) < n:
        for lst, sg in ((before, -1), (after, 1)):
            x = dd + timedelta(days=sg * k)
            if len(lst) < n and x.weekday() < 5:
                lst.append(int(f'{x:%Y%m%d}'))
        k += 1
    return before, after


def unreg_check(api, client, log, st, files, deadline) -> bool:
    """数据逻辑核查线程列的未登记整天缺口（unreg_681.ROWS）：
    - 主数据（extra/）：找这只这天所在的文件（最大 dte），文件里其实有就跳过；已在整天缺口清单就跳过；
      否则请求官方一次，记下官方有没有，再登记进整天缺口清单（官方有的，补漏下一遍照常并进官方文件）。
    - 2026 年 12 月（partial/2026-12/ 短块，不进主数据）：请求官方一次，有就另存 refetched/；没有就再探前后 3 个工作日，
      分新上市（之前都没有）、退市或停挂（之后都没有）、单日没有。
    结果记在第三批进度的 unreg 里。"""
    import polars as pl
    import unreg_681 as U
    res = st.setdefault('unreg', {})
    cur = repair.load_state(api, log)
    have = {(t['rel'], d) for t in cur for d in t['days']}
    add = []
    try:
        for ds, sym, d, part in U.ROWS:
            k = f'{ds}|{sym}|{d}'
            if k in res:
                continue
            if time.time() > deadline:
                return False
            rec = dict(ds=ds, sym=sym, day=d, partial=part)
            ep = EP.get(ds)
            dd = date(d // 10000, d // 100 % 100, d % 100)
            ds_ = f'{dd:%Y-%m-%d}'
            try:
                if d >= 20261201:
                    params = {'max_dte': 120, 'right': 'both', 'strike_range': None}
                    if ep in ('option-quote',):
                        params.update(interval='1m', start='0930', end='1600', max_dte=45)
                    if ep == 'option-trade-quote':
                        params.update(start='0930', end='1615', max_dte=None)

                    def ask(x):
                        try:
                            r_ = T.ENDPOINTS[ep](client, sym, x, x, dict(params))
                            return r_.height if r_ is not None else 0, r_
                        except Exception:  # noqa: BLE001
                            return 0, None
                    n, df = ask(dd)
                    rec['live_rows'] = n
                    if n:
                        rec['file_ref'] = O._save_ref(api, df, ds, sym, d, ep.split('-', 1)[1].replace('-', ''),
                                                      dict(request=f'{ds} {sym} {d} expiration=*', note='12 月短块这天没有'), log)
                        rec['status'] = '官方有，已另存 refetched/'
                    else:
                        b, a = _trading_days_near(d)
                        nb = [ask(date(x // 10000, x // 100 % 100, x % 100))[0] for x in b]
                        na = [ask(date(x // 10000, x // 100 % 100, x % 100))[0] for x in a]
                        rec.update(before=dict(zip(b, nb)), after=dict(zip(a, na)))
                        if not any(nb) and any(na):
                            rec['status'] = '官方也没有：之前都没有、之后有，多半是那天才开始挂期权（新上市）'
                        elif any(nb) and not any(na):
                            rec['status'] = '官方也没有：之前有、之后都没有，多半是退市或停挂'
                        elif not any(nb) and not any(na):
                            rec['status'] = '官方也没有：前后几天也都没有'
                        else:
                            rec['status'] = '官方也没有：只有这一天没有'
                else:
                    cand = []
                    for r in files:
                        if not r.startswith(ds + '/') or f'underlying={sym}/' not in r or f'year={dd.year}/' not in r:
                            continue
                        p = T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])
                        if not p or p[0] != ep or p[1].get('strike_range') or p[1].get('right', 'both') != 'both':
                            continue
                        lo, hi = p[2]
                        if lo <= dd <= hi:
                            cand.append((int(p[1].get('max_dte') or 0), r, p[1]))
                    if not cand:
                        rec['status'] = '库里没有这只这段时间的文件，不登记'
                    else:
                        _, rel, params = max(cand, key=lambda x: (x[0], x[1]))
                        rec['file'] = rel
                        try:
                            days = {int(f'{x:%Y%m%d}') for x in repair.remote_days(rel, files[rel])}
                        except Exception:  # noqa: BLE001
                            days = None
                        if part:            # 只缺一部分合约：重新请求，比已存的多就另存 refetched/（不改官方文件）
                            sto = O._read(api, rel, ['date', 'expiration', 'strike', 'right'])
                            sday = sto.filter(pl.col('date') == d).select('expiration', 'strike', 'right').unique()
                            (O.WORK / 'f' / rel).unlink(missing_ok=True)
                            try:
                                df = T.ENDPOINTS[ep](client, sym, dd, dd, dict(params))
                            except Exception as e:  # noqa: BLE001
                                df, rec['live_err'] = None, f'{T._kind(e)} {type(e).__name__}: {str(e)[:120]}'
                            lv = df.select('expiration', 'strike', 'right').unique() if df is not None and df.height else None
                            new = lv.join(sday, on=['expiration', 'strike', 'right'], how='anti') if lv is not None else None
                            rec.update(stored_contracts=sday.height, live_contracts=lv.height if lv is not None else 0,
                                       new_contracts=new.height if new is not None else 0)
                            if new is not None and new.height:
                                keep = df.join(new, on=['expiration', 'strike', 'right'])
                                rec['file_ref'] = O._save_ref(api, keep, ds, sym, d, ep.split('-', 1)[1].replace('-', '') + '_partfix',
                                                              dict(request=f'{ds} {sym} {d} expiration=*', official_file=rel,
                                                                   stored_contracts=sday.height, new_contracts=new.height), log)
                                rec['status'] = f'官方重新请求多出 {new.height} 个合约，已另存 refetched/'
                            else:
                                rec['status'] = '官方重新请求也只有这些合约，补不回'
                        elif days and d in days:
                            rec['status'] = '文件里其实有这天，不用补'
                        elif (rel, ds_) in have:
                            rec['status'] = '已在整天缺口清单，跳过'
                        else:
                            try:
                                df = T.ENDPOINTS[ep](client, sym, dd, dd, dict(params))
                                rec['live_rows'] = df.height if df is not None else 0
                            except Exception as e:  # noqa: BLE001
                                rec['live_rows'] = 0
                                rec['live_err'] = f'{T._kind(e)} {type(e).__name__}: {str(e)[:120]}'
                            rec['status'] = ('官方有，已登记整天缺口清单，补漏下一遍并进官方文件' if rec['live_rows']
                                             else '官方也没有，已登记整天缺口清单（每轮照旧重试）')
                            add.append({'rel': rel, 'days': [ds_], 'why': f"2026-12-24 补登记：数据逻辑核查线程列的未登记整天缺口；{rec['status']}"})
                            have.add((rel, ds_))
            except Exception as e:  # noqa: BLE001
                rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
            res[k] = rec
            if len(res) % 50 == 0:
                log(f'PHASEP 未登记整天缺口 {len(res)} / {len(U.ROWS)}')
    finally:
        if add:
            cur2 = repair.load_state(api, log)
            h2 = {(t['rel'], dd_) for t in cur2 for dd_ in t['days']}
            repair.save_state(api, cur2 + [a for a in add if (a['rel'], a['days'][0]) not in h2])
        E._save(api, PROG, st)
    return True


def unreg_md(st) -> list[str]:
    from collections import Counter
    import unreg_681 as U
    res = st.get('unreg', {})
    c = Counter(str(v.get('status', ''))[:40] for v in res.values())
    dec = [v for v in res.values() if v['day'] >= 20261201]
    return [f"- 未登记的整天缺口（数据逻辑核查线程列的 {len(U.ROWS)} 条）：查了 {len(res)} 条：" + '；'.join(f'{k} {n} 条' for k, n in c.most_common()),
            '  - 只缺一部分合约的：' + '；'.join(f"{v['ds']} {v['sym']} {v['day']}：{v.get('status')}" for v in res.values() if v.get('partial')),
            '  - 2026 年 12 月的：' + '；'.join(f"{v['ds']} {v['sym']} {v['day']}：{v.get('status')}" for v in dec)]


def _find_file(files, ds, sym, dd):
    ep = EP.get(ds)
    cand = []
    for r in files:
        if not r.startswith(ds + '/') or f'underlying={sym}/' not in r or f'year={dd.year}/' not in r:
            continue
        p = T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])
        if not p or p[0] != ep or p[1].get('strike_range') or p[1].get('right', 'both') != 'both':
            continue
        lo, hi = p[2]
        if lo <= dd <= hi:
            cand.append((int(p[1].get('max_dte') or 0), r, p[1]))
    return max(cand, key=lambda x: (x[0], x[1]))[1:] if cand else (None, None)


def adj_left(api, client, log, st, files, deadline) -> bool:
    """官方仍没有的 98 条：用 标的+1..4 的调整代码按原文件规格请求那天；取到的和官方前后交易日比连续性（有一边接得上，或两边都配不上合约），
    对的存 remapped/<原文件路径>，并把这条从整天缺口清单拿掉；都取不到的照旧留在清单。"""
    import polars as pl
    import unreg_left98 as U
    res = st.setdefault('adj_left', {})
    undo = set()
    try:
        for ds, sym, d in U.ROWS:
            k = f'{ds}|{sym}|{d}'
            if k in res:
                continue
            if time.time() > deadline:
                return False
            rec = dict(ds=ds, sym=sym, day=d, tried={})
            dd = date(d // 10000, d // 100 % 100, d % 100)
            try:
                rel, params = _find_file(files, ds, sym, dd)
                if not rel:
                    rec['status'] = '找不到官方文件'
                else:
                    ep = EP[ds]
                    got = None
                    for i in range(1, 5):
                        root = f'{sym}{i}'
                        try:
                            df = T.ENDPOINTS[ep](client, root, dd, dd, dict(params))
                            n = df.height if df is not None else 0
                        except Exception as e:  # noqa: BLE001
                            n, df = 0, None
                            rec['tried'][root] = T._kind(e)
                            continue
                        rec['tried'][root] = n
                        if n:
                            got = (root, df)
                            break
                    if not got:
                        rec['status'] = '调整代码 1–4 也都没有，补不回'
                    else:
                        root, df = got
                        off = O._read(api, rel)
                        ds_ = sorted(off['date'].unique().to_list())
                        prev = max([x for x in ds_ if x < d], default=None)
                        nxt = min([x for x in ds_ if x > d], default=None)
                        kind = 'quote' if ds == 'option_quote_1m' else ds
                        cp = O._cont(df, off.filter(pl.col('date') == prev), kind) if prev else dict(n=0)
                        cn = O._cont(df, off.filter(pl.col('date') == nxt), kind) if nxt else dict(n=0)
                        (O.WORK / 'f' / rel).unlink(missing_ok=True)
                        sides = [c for c in (cp, cn) if c.get('n', 0) >= 5 and c.get('ratio') is not None]
                        ok = (not sides) or any(0.67 <= c['ratio'] <= 1.5 for c in sides)
                        rec.update(root=root, rows=df.height, prev_check=cp, next_check=cn, ok=ok)
                        if not ok:
                            rec['status'] = f'{root} 有数据，但和前后交易日都接不上，不存'
                        elif _save_remap(api, rel, df, dict(day=d, root=root, rows=df.height, cont=dict(prev_check=cp, next_check=cn),
                                                            source='phase_p 调整代码补整天缺口（2026-12-25）'), log):
                            rec['status'] = f'用 {root} 取到，已存 remapped/'
                            rec['file'] = f'{O.REMAP}/{rel}'
                            undo.add((rel, f'{dd:%Y-%m-%d}'))
                        else:
                            rec['status'] = f'{root} 取到，存或读回失败'
            except Exception as e:  # noqa: BLE001
                rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
            res[k] = rec
            log('PHASEP 调整代码补整天 ' + json.dumps(rec, ensure_ascii=False, default=str)[:600])
    finally:
        if undo:
            cur = repair.load_state(api, log)
            repair.save_state(api, [t for t in cur if (t['rel'], t['days'][0]) not in undo])
        E._save(api, PROG, st)
    return True


# ------------------------------------------------------------------ EOD 收盘报价仍为 0 的池标的·月：收盘时点报价里也没有的，试收盘前几个时点
PRE_TIMES = ('16:00:00', '15:59:00', '15:55:00', '15:45:00', '15:30:00')
EARLY_TIMES = ('13:15:00', '13:00:00', '12:59:00', '12:55:00', '12:45:00', '12:30:00')   # 13:00 提前收盘的日子


def preclose(api, client, log, st, deadline) -> bool:
    """第二批按季度对照后补不上的池标的·月（收盘时点报价里没有这些合约，或同季度没有正常日子可对照）：
    在这个月第一个缺口日上依次试 PRE_TIMES，找第一个能给到缺口合约报价（ask > 0，覆盖 ≥ 20%）的时点；同季度有 EOD 正常的日子时，
    先在那天用同一时点和官方收盘报价对照，一致率 < 0.9 不补。取到的按月另存
    rebuilt/option_eod/underlying=S/year=Y/S_eod_preclose_YYYYMM.parquet（每行带 quote_time、validated），不是收盘那一刻的报价，单独标明。"""
    import polars as pl
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor
    from eodq_pool_list import ROWS
    ost = E._load(api, O.PROG, {})
    pdone, pval = ost.get('pool_done', {}), ost.get('pool_val', {})
    eod = E._list(api, 'option_eod')
    months = defaultdict(list)
    for sym, d, *_ in ROWS:
        months[(sym, d // 100)].append(d)
    todo = []
    for (sym, ym), ds_ in sorted(months.items()):
        per = O._period(ds_[0])
        dk = pdone.get(f'{sym}|{ym}|{per}', {})
        v = pval.get(f'{sym}|{per}', {})
        if dk.get('status', '').startswith('已补'):
            continue
        todo.append((sym, ym, per, sorted(ds_), v.get('check_days') or []))
    res = st.setdefault('preclose', {})
    for sym, ym, per, ds_, chk in todo:
        k = f'{sym}|{ym}'
        if k in res:
            continue
        if time.time() > deadline:
            return False
        rec = dict(sym=sym, month=ym, days=len(ds_))
        try:
            rel = O._best_file(eod, 'option_eod', sym, ym // 100, 'option-eod')
            off = O._read(api, rel).filter(pl.col('date').is_in(ds_))
            hole = off.filter((pl.col('bid') == 0) & (pl.col('ask') == 0)).select(*E.KEYS)
            dte = O._dte(sym, rel)
            t_ok = None
            h0 = hole.filter(pl.col('date') == ds_[0])
            for t in PRE_TIMES:
                src = E._at_time(client, sym, ds_[0], t, dte)
                n = h0.join(src.filter(pl.col('ask') > 0), on=E.KEYS, how='inner').height if src.height else 0
                rec.setdefault('probe', {})[t] = n
                if h0.height and n >= 0.2 * h0.height:
                    t_ok = t
                    break
            if not t_ok:
                rec['status'] = '收盘前这几个时点也都没有报价，补不回'
            else:
                rec['quote_time'] = t_ok
                validated = None
                if chk:
                    cd = chk[0]
                    crel = O._best_file(eod, 'option_eod', sym, cd // 10000, 'option-eod')
                    ev = O._read(api, crel).filter((pl.col('date') == cd) & (pl.col('ask') > 0))
                    sv = E._at_time(client, sym, cd, t_ok, dte)
                    m = E._match(ev, sv) if hasattr(E, '_match') else None
                    rec['check'] = dict(day=cd, match=m)
                    validated = bool(m and (m.get('match', 0) if isinstance(m, dict) else m) >= 0.9)
                rec['validated'] = validated
                if validated is False:
                    rec['status'] = f'{t_ok} 有报价，但和正常日子的官方收盘报价对不上，不补'
                else:
                    with ThreadPoolExecutor(4) as ex:
                        parts = list(ex.map(lambda d: E._at_time(client, sym, d, t_ok, dte), ds_))
                    src = pl.concat([p_ for p_ in parts if p_.height]) if any(p_.height for p_ in parts) else None
                    f = hole.join(src.filter(pl.col('ask') > 0).unique(subset=E.KEYS, keep='last'), on=E.KEYS, how='inner') \
                        if src is not None else None
                    rec.update(hole_rows=hole.height, filled_rows=f.height if f is not None else 0)
                    if f is None or not f.height:
                        rec['status'] = '补不回：这个时点缺口合约也没有报价'
                    else:
                        f = f.with_columns(pl.lit(f'at_{t_ok[:5].replace(":", "")}').alias('source'), pl.lit(t_ok).alias('quote_time'),
                                           pl.lit(validated if validated is not None else False).alias('validated'), pl.lit(sym).alias('symbol'))
                        rrel = f'option_eod/underlying={sym}/year={ym // 100}/{sym}_eod_preclose_{ym}.parquet'
                        p = WORK / 'out' / rrel
                        p.parent.mkdir(parents=True, exist_ok=True)
                        f.write_parquet(p, compression='zstd', compression_level=19)
                        pj = p.parent / (p.name + '.json')
                        pj.write_text(json.dumps(dict(
                            note=f'官方 EOD 这些合约收盘买卖价为 0，收盘时点（16:15 等）的报价也没有；本文件是 ThetaData 当天 {t_ok}（美东）的报价，'
                                 '不是收盘那一刻的报价。validated=是否在同季度正常日子上和官方收盘报价对照过一致；官方文件未改动。',
                            official_file=f'{R.REMOTE}/{rel}', quote_time=t_ok, check=rec.get('check'), rows=f.height,
                            created=E._now(), keys=E.KEYS), ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                        api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                        q = WORK / 'chk' / rrel
                        n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', q)).height
                        q.unlink(missing_ok=True)
                        p.unlink(missing_ok=True)
                        rec.update(file=f'{E.PREFIX}/{rrel}', status=f'已补（{t_ok}）' if n == f.height else f'读回不一致 {n}')
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        if not rec['status'].startswith('出错'):
            res[k] = rec
        log('PHASEP 收盘前报价 ' + json.dumps(rec, ensure_ascii=False, default=str)[:600])
        E._save(api, PROG, st)
    return True


def save_unmatched(api, client, log, st, deadline) -> bool:
    """2026-12-30 Elaina 选了另存：收盘价补数里「某时点有报价，但和正常日子的官方收盘报价对不上，不补」的标的·月，
    照那个时点逐天重新请求、坏的那天跳过，另存 rebuilt/option_eod/underlying=S/year=Y/S_eod_unmatched_YYYYMM[_early].parquet
    （validated=false，回测默认不读）。已经另存补过的合约·日不重复存。官方文件不动。"""
    import polars as pl
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor
    import eodq_refix667 as RF
    import eodq_refix533 as R533
    from eodq_pool_list import ROWS as PROWS
    eod = E._list(api, 'option_eod')
    days = defaultdict(set)
    for sym, d, *_ in PROWS:
        days[('preclose', sym, d // 100, False)].add(d)
    for row in RF.ROWS:
        days[('refix', row[0], row[1] // 100, False)].add(row[1])
    for sym, d, e in R533.ROWS:
        days[('refix2', sym, d // 100, bool(e))].add(d)
    todo = []
    for src_key in ('preclose', 'refix', 'refix2'):
        for k, v in st.get(src_key, {}).items():
            if '有报价，但和正' not in str(v.get('status', '')):
                continue
            t = v.get('quote_time') or str(v.get('status', '')).split(' ', 1)[0]
            early = k.endswith('|early')
            ds_ = sorted(days.get((src_key, v['sym'], v['month'], early), ()))
            if ds_:
                todo.append((src_key, k, v['sym'], v['month'], early, t, ds_, v.get('check')))
    res = st.setdefault('unmatched', {})
    reb = {it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{E.PREFIX}/option_eod/', recursive=True)
           if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet')}
    for src_key, k0, sym, ym, early, t, ds_, chk in todo:
        k = f'{src_key}|{k0}'
        if k in res:
            continue
        if time.time() > deadline:
            return False
        rec = dict(sym=sym, month=ym, from_=src_key, quote_time=t, early=early, days=len(ds_))
        try:
            if src_key == 'preclose':
                rel = O._best_file(eod, 'option_eod', sym, ym // 100, 'option-eod')
                off = O._read(api, rel).filter(pl.col('date').is_in(ds_))
            else:
                rel, off = _eod_file_for(api, eod, sym, ds_)
            if not rel:
                rec['status'] = '找不到这几天收盘买卖价为 0 的原文件'
                res[k] = rec
                continue
            hole = off.filter((pl.col('bid') == 0) & (pl.col('ask') == 0)).select(*E.KEYS)
            have = []
            for pth in reb:
                nm = pth.rsplit('/', 1)[1]
                if f'underlying={sym}/' in pth and str(ym) in nm and any(x in nm for x in ('closequote', 'preclose', 'refix', 'unmatched')):
                    try:
                        have.append(pl.read_parquet(E._dl(api, pth, WORK / 'have' / pth), columns=E.KEYS))
                    except Exception:  # noqa: BLE001
                        pass
            if have:
                hole = hole.join(pl.concat(have).unique(), on=E.KEYS, how='anti')
            if not hole.height:
                rec['status'] = '这几天的缺口行都已经另存过了'
                res[k] = rec
                continue
            dte = O._dte(sym, rel)
            hd = sorted(set(hole['date'].to_list()))
            bad = {}

            def _safe(d):
                try:
                    return E._at_time(client, sym, d, t, dte)
                except Exception as e_:  # noqa: BLE001
                    bad[d] = f'{type(e_).__name__}: {str(e_)[:100]}'
                    return pl.DataFrame()
            with ThreadPoolExecutor(4) as ex:
                parts = list(ex.map(_safe, hd))
            src = pl.concat([p_ for p_ in parts if p_.height]) if any(p_.height for p_ in parts) else None
            f = hole.join(src.filter(pl.col('ask') > 0).unique(subset=E.KEYS, keep='last'), on=E.KEYS, how='inner') if src is not None else None
            rec.update(hole_rows=hole.height, hole_days=len(hd), saved_rows=f.height if f is not None else 0)
            if bad:
                rec['bad_days'] = bad
            if f is None or not f.height:
                rec['status'] = '这个时点缺口合约也没有报价，存不了'
            else:
                f = f.with_columns(pl.lit(f'at_{t[:5].replace(":", "")}').alias('source'), pl.lit(t).alias('quote_time'),
                                   pl.lit(False).alias('validated'), pl.lit(sym).alias('symbol'))
                rrel = f'option_eod/underlying={sym}/year={ym // 100}/{sym}_eod_unmatched_{ym}{"_early" if early else ""}.parquet'
                p = WORK / 'out' / rrel
                p.parent.mkdir(parents=True, exist_ok=True)
                f.write_parquet(p, compression='zstd', compression_level=19)
                pj = p.parent / (p.name + '.json')
                pj.write_text(json.dumps(dict(
                    note=(f'官方 EOD 这些合约收盘买卖价为 0。本文件是 ThetaData 当天 {t}（美东）的报价；同一时点在正常日子上和官方收盘报价对照'
                          '对不上（官方取价时点比这晚），所以没有当成补好。2026-12-30 按用户选择另存一份，validated=false，回测默认不读。官方文件未改动。'),
                    official_file=f'{R.REMOTE}/{rel}', quote_time=t, check=chk, rows=f.height, days=sorted(set(f['date'].to_list())),
                    bad_days=bad, created=E._now(), keys=E.KEYS), ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                q = WORK / 'chk' / rrel
                n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', q)).height
                q.unlink(missing_ok=True)
                p.unlink(missing_ok=True)
                reb.add(f'{E.PREFIX}/{rrel}')
                rec.update(file=f'{E.PREFIX}/{rrel}', saved_days=len(set(f['date'].to_list())),
                           status=(f'已另存 {f.height} 行' if n == f.height else f'读回不一致 {n}') + (f'；{len(bad)} 天官方请求报错，跳过' if bad else ''))
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        ec = st.setdefault('unmatched_errs', {})
        if str(rec['status']).startswith('出错'):
            ec[k] = ec.get(k, 0) + 1
        if not str(rec['status']).startswith('出错') or ec.get(k, 0) >= 3:
            res[k] = rec
        log('PHASEP 另存对不上的报价 ' + json.dumps(rec, ensure_ascii=False, default=str)[:600])
        E._save(api, PROG, st)
    return True


def unmatched_md(st) -> str:
    from collections import Counter
    u = st.get('unmatched', {})
    if not u:
        return ''
    ok = [v for v in u.values() if str(v.get('status', '')).startswith('已另存')]
    c = Counter('已另存' if str(v.get('status', '')).startswith('已另存') else str(v.get('status', ''))[:18] for v in u.values())
    return (f"- 对不上官方收盘价的报价另存（12-30 用户选另存，validated=false，回测默认不读）：{len(u)} 组："
            + '；'.join(f'{k} {n} 组' for k, n in c.most_common())
            + f"；另存 {sum(v.get('saved_days', 0) for v in ok)} 个标的·日、{sum(v.get('saved_rows', 0) for v in ok)} 行"
            + '\n  - 文件：' + '；'.join(f"{v['sym']} {v['month']}{' 提前收盘' if v.get('early') else ''} {v.get('saved_rows')} 行"
                                         for v in sorted(ok, key=lambda v: (v['sym'], v['month']))))


# ------------------------------------------------------------------ 2026-12-25 数据逻辑核查线程复查：调整代码取回的不算补好
REREG_ID = '2026-12-25r'
REREG_WHY = ('2026-12-25 放回：remapped/ 里是调整代码（拆股、合股、分拆、分红当天）的旧合约，行权价没换算，和当天标的价对不上，'
             '不算补好（数据逻辑核查线程复查）；remapped/ 文件保留')


def reregister_remapped(api, log, st) -> dict:
    """remapped/ 里每个文件 meta 的 entries（每条一天），那天若不在整天缺口清单里就放回去并写明原因。remapped/ 文件不动、不删。"""
    items = [it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=O.REMAP + '/', recursive=True)
             if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet.json') and '/_quarantine/' not in it.path]
    cur = repair.load_state(api, log)
    have = {(t['rel'], d) for t in cur for d in t['days']}
    add, n_ent, errs = [], 0, []
    for mp in sorted(items):
        rel = mp[len(O.REMAP) + 1:-len('.json')]
        try:
            meta = json.loads(E._dl(api, mp, WORK / 'rr' / mp).read_text(encoding='utf-8'))
        except Exception as e:  # noqa: BLE001
            errs.append(f'{mp}: {type(e).__name__}')
            continue
        for en in meta.get('entries', []):
            n_ent += 1
            dstr = str(en.get('day', '')).replace('-', '')
            if len(dstr) != 8:
                continue
            ds_ = f'{dstr[:4]}-{dstr[4:6]}-{dstr[6:]}'
            if (rel, ds_) not in have:
                add.append({'rel': rel, 'days': [ds_], 'why': REREG_WHY + f"（代码 {en.get('root')}）"})
                have.add((rel, ds_))
    if add:
        cur2 = repair.load_state(api, log)
        h2 = {(t['rel'], d) for t in cur2 for d in t['days']}
        repair.save_state(api, cur2 + [a for a in add if (a['rel'], a['days'][0]) not in h2])
    res = dict(id=REREG_ID, files=len(items), entries=n_ent, added_back=len(add), errors=errs, at=E._now())
    log(f'PHASEP 调整代码数据不算补好：remapped/ {len(items)} 个文件、{n_ent} 条，放回整天缺口清单 {len(add)} 条，出错 {len(errs)}')
    return res


def _eod_file_for(api, eod, sym, ds_):
    """这几天所在的 EOD 文件：文件名的区间要覆盖这几天，且文件里这几天真有收盘买卖价为 0 的行；按 dte 从大到小试。
    （2026-12-25 前按年取最大 dte 的文件，那个文件可能不含这个月，读出 0 行就当成“没有要补的”——数据逻辑核查线程查出 667 处漏补。）"""
    import polars as pl
    lo_d = date(ds_[0] // 10000, ds_[0] // 100 % 100, ds_[0] % 100)
    hi_d = date(ds_[-1] // 10000, ds_[-1] // 100 % 100, ds_[-1] % 100)
    cands = []
    for r in eod:
        if f'underlying={sym}/' not in r:
            continue
        p = T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])
        if not p or p[0] != 'option-eod' or p[1].get('strike_range') or p[1].get('right', 'both') != 'both':
            continue
        lo, hi = p[2]
        if lo <= lo_d and hi_d <= hi:
            cands.append((int(p[1].get('max_dte') or 0), r))
    for _, r in sorted(cands, reverse=True):
        off = O._read(api, r).filter(pl.col('date').is_in(ds_))
        hole = off.filter((pl.col('bid') == 0) & (pl.col('ask') == 0))
        if hole.height:
            return r, off
    return None, None


def refix667(api, client, log, st, deadline, rows=None, key='refix', tag='refix', early=frozenset()) -> bool:
    """漏补的 667 处收盘买卖价：按月份挑对原文件，先用这只同季度对照过的收盘时点（第二批的结果），没有或拿不到再试收盘前时点
    （同 preclose：在同季度正常日子上和官方收盘报价对照，对不上不补；没有正常日子可对照的标 validated=false）。
    另存 rebuilt/option_eod/underlying=S/year=Y/S_eod_refix_YYYYMM.parquet（带 source、quote_time、validated）。"""
    import polars as pl
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor
    import eodq_refix667 as RF
    ost = E._load(api, O.PROG, {})
    pval = ost.get('pool_val', {})
    eod = E._list(api, 'option_eod')
    months = defaultdict(list)
    for row in (rows if rows is not None else RF.ROWS):
        sym, d = row[0], row[1]
        months[(sym, d // 100, d in early)].append(d)
    res = st.setdefault(key, {})
    reb = {it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{E.PREFIX}/option_eod/', recursive=True)
           if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet')}
    for (sym, ym, is_early), ds_ in sorted(months.items(), key=lambda kv: -len(kv[1])):
        k = f'{sym}|{ym}' + ('|early' if is_early else '')
        if k in res:
            continue
        if time.time() > deadline:
            return False
        ds_ = sorted(ds_)
        per = O._period(ds_[0])
        v = pval.get(f'{sym}|{per}', {})
        rec = dict(sym=sym, month=ym, days=len(ds_))
        try:
            rel, off = _eod_file_for(api, eod, sym, ds_)
            if not rel:
                rec['status'] = '找不到这几天收盘买卖价为 0 的原文件（可能已经补好或文件里没有这几天）'
            else:
                rec['file'] = rel.rsplit('/', 1)[1]
                hole = off.filter((pl.col('bid') == 0) & (pl.col('ask') == 0)).select(*E.KEYS)
                # 已经另存补过的行（closequote / preclose / refix 文件）不再补，免得重复
                have = []
                for pth in reb:
                    nm = pth.rsplit('/', 1)[1]
                    if f'underlying={sym}/' in pth and str(ym) in nm and ('closequote' in nm or 'preclose' in nm or 'refix' in nm):
                        try:
                            have.append(pl.read_parquet(E._dl(api, pth, WORK / 'have' / pth), columns=E.KEYS))
                        except Exception:  # noqa: BLE001
                            pass
                if have:
                    hole = hole.join(pl.concat(have).unique(), on=E.KEYS, how='anti')
                rec['already_filled_skipped'] = sum(h.height for h in have)
                dte = O._dte(sym, rel)
                if is_early:      # 13:00 提前收盘的那天（指数期权 13:15）：只试 13:15 到 12:30
                    times = list(EARLY_TIMES)
                else:
                    times = ([v['time']] if v.get('source') and v.get('time') else []) + [t for t in PRE_TIMES if t != v.get('time')]
                if not hole.height:
                    rec['status'] = '这几天的缺口行都已经另存补过了'
                    res[k] = rec
                    continue
                ds_ = sorted(set(hole['date'].to_list()))
                bad = {}

                def _safe(d, t):      # 12-26：逐天请求；官方某天数据损坏（请求报错）只跳过那天，不连累整个月
                    try:
                        return E._at_time(client, sym, d, t, dte)
                    except Exception as e_:  # noqa: BLE001
                        bad[d] = f'{type(e_).__name__}: {str(e_)[:100]}'
                        return pl.DataFrame()
                t_ok = None
                for d0 in ds_[:6]:            # 探时点：从第一个没报错的那天探
                    h0 = hole.filter(pl.col('date') == d0)
                    for t in times:
                        src = _safe(d0, t)
                        if d0 in bad:
                            break
                        n = h0.join(src.filter(pl.col('ask') > 0), on=E.KEYS, how='inner').height if src.height else 0
                        rec.setdefault('probe', {})[f'{d0} {t}'] = n
                        if h0.height and n >= 0.2 * h0.height:
                            t_ok = t
                            break
                    if d0 not in bad:
                        break
                if bad and len(bad) == len(ds_[:6]) and not t_ok:
                    rec['bad_days'] = bad
                    if len(ds_) <= 6:      # 剩下的天全是官方请求报错的：记下来，不再每轮重试
                        nf = all('NotFound' in v_ for v_ in bad.values())
                        rec['status'] = ('官方这几天没有数据，补不回' if nf else '官方这几天的数据损坏（请求报错），补不回')
                        res[k] = rec
                        log('PHASEP 漏补收盘报价 ' + json.dumps(rec, ensure_ascii=False, default=str)[:600])
                        E._save(api, PROG, st)
                        continue
                    raise RuntimeError(f'前 {len(bad)} 天请求都报错')
                if not t_ok:
                    rec['status'] = '收盘和收盘前这几个时点都没有报价，补不回'
                else:
                    is_close = bool(v.get('source')) and t_ok == v.get('time') and not is_early
                    validated = True if is_close else None
                    if not is_close and not is_early and v.get('check_days'):
                        cd = v['check_days'][0]
                        cands = [r for r in eod if f'underlying={sym}/' in r and f'year={cd // 10000}/' in r]
                        ev = None
                        for r in sorted(cands, key=lambda r: -O._dte(sym, r)):
                            x = O._read(api, r).filter((pl.col('date') == cd) & (pl.col('ask') > 0))
                            if x.height:
                                ev = x
                                break
                        if ev is not None:
                            m = E._match(ev, E._at_time(client, sym, cd, t_ok, dte))
                            rec['check'] = dict(day=cd, match=m)
                            validated = m.get('match', 0) >= 0.9
                    rec.update(quote_time=t_ok, validated=validated, close_time=is_close)
                    if validated is False:
                        rec['status'] = f'{t_ok} 有报价，但和正常日子的官方收盘报价对不上，不补'
                    else:
                        with ThreadPoolExecutor(4) as ex:
                            parts = list(ex.map(lambda d: _safe(d, t_ok), [d for d in ds_ if d not in bad]))
                        src = pl.concat([p_ for p_ in parts if p_.height]) if any(p_.height for p_ in parts) else None
                        f = hole.join(src.filter(pl.col('ask') > 0).unique(subset=E.KEYS, keep='last'), on=E.KEYS, how='inner') \
                            if src is not None else None
                        rec.update(hole_rows=hole.height, filled_rows=f.height if f is not None else 0)
                        if f is None or not f.height:
                            rec['status'] = '补不回：这个时点缺口合约也没有报价'
                        else:
                            f = f.with_columns(pl.lit(('close_' if is_close else 'at_') + t_ok[:5].replace(':', '')).alias('source'),
                                               pl.lit(t_ok).alias('quote_time'), pl.lit(bool(validated)).alias('validated'),
                                               pl.lit(sym).alias('symbol'))
                            rrel = f'option_eod/underlying={sym}/year={ym // 100}/{sym}_eod_{tag}_{ym}{"_early" if is_early else ""}.parquet'
                            p = WORK / 'out' / rrel
                            p.parent.mkdir(parents=True, exist_ok=True)
                            f.write_parquet(p, compression='zstd', compression_level=19)
                            pj = p.parent / (p.name + '.json')
                            pj.write_text(json.dumps(dict(
                                note=('官方 EOD 这些合约收盘买卖价为 0；2026-12-25 按月份挑对原文件后重新请求 ThetaData 当天 '
                                      f'{t_ok}（美东）的报价补。close_ 开头的 source 是这只同季度对照过的收盘时点，at_ 开头的是收盘前时点、'
                                      '不是收盘那一刻；validated=是否和正常日子官方收盘报价对照一致。官方文件未改动。'),
                                official_file=f'{R.REMOTE}/{rel}', quote_time=t_ok, rows=f.height, created=E._now(), keys=E.KEYS),
                                ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                            api.batch_bucket_files(repair.BUCKET, add=[(str(p), f'{E.PREFIX}/{rrel}'), (str(pj), f'{E.PREFIX}/{rrel}.json')])
                            q = WORK / 'chk' / rrel
                            n = pl.read_parquet(E._dl(api, f'{E.PREFIX}/{rrel}', q)).height
                            q.unlink(missing_ok=True)
                            p.unlink(missing_ok=True)
                            if bad:
                                rec['bad_days'] = bad
                            rec.update(out_file=f'{E.PREFIX}/{rrel}',
                                       status=(f'已补（{t_ok}{"，收盘时点" if is_close else ""}）' if n == f.height else f'读回不一致 {n}')
                                       + (f'；{len(bad)} 天官方请求报错，跳过' if bad else ''))
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        if not rec['status'].startswith('出错'):
            res[k] = rec
        log('PHASEP 漏补收盘报价 ' + json.dumps(rec, ensure_ascii=False, default=str)[:600])
        E._save(api, PROG, st)
    return True


GREEKS_PROBE = [('VIX', 20201026), ('VIX', 20210315), ('VIX', 20251205), ('SPXW', 20200813), ('SPXW', 20210604), ('SPX', 20200803),
                ('OEX', 20210105), ('XSP', 20201102)]


def greeks_probe(api, log, st) -> dict:
    """Greeks EOD 重算之前先看清楚（只读，不请求 ThetaData）：这些天 Greeks EOD 文件有哪些列、标的价在不在、
    官方 IV 为 0 的占几成；同一天收盘报价有没有补上（rebuilt/ 的 closequote、preclose、refix 文件）；前一交易日官方 Greeks 正常的行有多少。"""
    import polars as pl
    ge = E._list(api, 'option_greeks_eod')
    reb = {it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{E.PREFIX}/option_eod/', recursive=True)
           if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet')}
    out = {}
    for sym, d in GREEKS_PROBE:
        rec = {}
        try:
            y, m = d // 10000, d // 100 % 100
            cands = [r for r in ge if f'underlying={sym}/' in r and f'year={y}/' in r]
            rel = None
            for r in sorted(cands, key=lambda r: -O._dte(sym, r)):
                p = T._parse_name(sym, r.rsplit('/', 1)[1][:-len('.parquet')])
                if p and p[2][0] <= date(y, m, d % 100) <= p[2][1]:
                    rel = r
                    break
            if not rel:
                rec['status'] = '没有 Greeks EOD 文件'
            else:
                g = O._read(api, rel)
                day = g.filter(pl.col('date') == d)
                prev = max([x for x in g['date'].unique().to_list() if x < d], default=None)
                pd_ = g.filter(pl.col('date') == prev) if prev else g.head(0)
                rec.update(file=rel.rsplit('/', 1)[1], columns=g.columns, rows=day.height,
                           under=float(day['underlying_price'].median()) if 'underlying_price' in day.columns and day.height else None,
                           iv_zero=float((day['implied_volatility'] <= 0).mean()) if 'implied_volatility' in day.columns and day.height else None,
                           prev=prev, prev_iv_ok=int((pd_['implied_volatility'] > 0).sum()) if 'implied_volatility' in pd_.columns else None,
                           sample=day.head(2).to_dicts())
                (O.WORK / 'f' / rel).unlink(missing_ok=True)
            rec['quote_files'] = sorted(p.rsplit('/', 1)[1] for p in reb if f'underlying={sym}/' in p and str(d // 100) in p)
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        out[f'{sym}|{d}'] = rec
        log('PHASEP Greeks 探查 ' + json.dumps({f'{sym}|{d}': rec}, ensure_ascii=False, default=str)[:3000])
    return out


def run(api, client, log=print, deadline_s: float = 1200) -> dict | None:
    """做完返回 dict(md=..., elapsed=..., done=True)；没做完返回 dict(done=False)，下一轮接着做；之前已经做完返回 None。"""
    t0 = time.time()
    dl = t0 + deadline_s
    WORK.mkdir(parents=True, exist_ok=True)
    O.WORK.mkdir(parents=True, exist_ok=True)
    st = E._load(api, PROG, {})
    import oi_fill as _of
    if st.get('oi_probe_v') != _of.PROBE_V:      # 加了 07-15 SPXW，重试一次
        st.pop('oi_probe', None)
        st.pop('oi_probe_md', None)
        st['oi_probe_v'] = _of.PROBE_V
    if 'oi_probe' not in st:      # 12-30 持仓量漏行：先在 12-22 四只上只读试请求（很小），看能不能要回来
        import oi_fill
        try:
            st['oi_probe'] = oi_fill.probe(api, client, log)
        except Exception as e:  # noqa: BLE001
            log(f'PHASEP OI 试请求出错 {type(e).__name__}: {str(e)[:200]}')
            st['oi_probe'] = {'error': f'{type(e).__name__}: {str(e)[:200]}'}
        st['oi_probe_md'] = oi_fill.probe_md(st['oi_probe'])
        st['_post'] = True
        st.pop('done', None)
        E._save(api, PROG, st)
    if 'oi_probe' in st and 'oi_probe_md' not in st:      # 试请求在旧代码里跑过，补上摘要
        import oi_fill
        st['oi_probe_md'] = oi_fill.probe_md(st['oi_probe'])
        st['_post'] = True
    if st.get('oi_reopen') != _of.PROBE_V and 'oi_probe' in st:      # 第三批已标做完：重新打开，好把试请求结果写进摘要、能补就接着补
        st.pop('done', None)
        st['oi_reopen'] = _of.PROBE_V
        st['_post'] = True
        E._save(api, PROG, st)
    if st.get('adj_rule') != ADJ_RULE:          # 规则改过：按旧规则判成不连续没存的，清掉重做
        for v in st.get('adj', {}).values():
            if any('不连续' in str(fr.get('status')) for fr in v.get('files', {}).values()):
                v['files'] = {r: fr for r, fr in v['files'].items() if '不连续' not in str(fr.get('status'))}
                v.pop('status', None)
                st.pop('done', None)
        for v in st.get('fix', {}).values():     # 前一天也整天为 0 时没找到对照合约（RUT 2026-02-10），对照日改成往前找，重做
            if str(v.get('status', '')).startswith('逐笔对照不达标（[]）'):
                for k in ('status', 'check', 'check_day'):
                    v.pop(k, None)
                st.pop('done', None)
        st['adj_rule'] = ADJ_RULE
        E._save(api, PROG, st)
    if st.get('rereg', {}).get('id') != REREG_ID:
        st['rereg'] = reregister_remapped(api, log, st)
        E._save(api, PROG, st)
    if st.get('redo15') != '2026-12-30u':     # 用户选另存对不上的报价，重新打开
        st.pop('done', None)
        st['redo15'] = '2026-12-30u'
        E._save(api, PROG, st)
    if st.get('redo14') != '2026-12-29g':     # Greeks 反推不出利率的 3 组借相邻月重做
        st.pop('done', None)
        st['redo14'] = '2026-12-29g'
        E._save(api, PROG, st)
    if st.get('redo13') != '2026-12-27c':     # 第三批 12-26 19:52 已标做完，Greeks 出错的 3 组和收盘价的修改没跑上，重新打开
        st.pop('done', None)
        st['redo13'] = '2026-12-27c'
        E._save(api, PROG, st)
    if st.get('redo12') != '2026-12-27a':     # 收盘价出错的组逐天重请求；Greeks 改对照日、借利率、买价 0 也算，全部重做
        st.pop('done', None)
        st['redo12'] = '2026-12-27a'
        E._save(api, PROG, st)
    if st.get('redo11') != '2026-12-26s':     # 摘要里列出 Greeks 重算了哪些标的·月（不重算）
        st.pop('done', None)
        st['redo11'] = '2026-12-26s'
        E._save(api, PROG, st)
    if st.get('redo10') != '2026-12-26m':     # Greeks 重算改了口径（日历日、利率由官方 d1 反推、容差），对不上的组重做
        st.pop('done', None)
        st['redo10'] = '2026-12-26m'
        E._save(api, PROG, st)
    if st.get('redo9') != '2026-12-26d':      # Greeks 重算一行都没对上：抽官方样本进日志，离线找口径
        st.pop('done', None)
        st['redo9'] = '2026-12-26d'
        E._save(api, PROG, st)
    if st.get('redo8') != '2026-12-26g':      # 第三批 12-25 13:48 已做完；新加的 Greeks EOD 重算接在后面，重新打开
        st.pop('done', None)
        st['redo8'] = '2026-12-26g'
        E._save(api, PROG, st)
    if st.get('redo7') != '2026-12-25g':
        st.pop('done', None)
        st['redo7'] = '2026-12-25g'
        E._save(api, PROG, st)
    if st.get('redo6') != '2026-12-25f':
        st.pop('done', None)
        st['redo6'] = '2026-12-25f'
        E._save(api, PROG, st)
    if st.get('redo5') != '2026-12-25t':      # 成交列：最大 dte 文件这天没行的（552 个）换小 dte 文件重做
        ost_ = E._load(api, O.PROG, {})
        td_ = ost_.get('tradeagg_done', {})
        for k_ in [k_ for k_, v_ in td_.items() if v_.get('status') == '这天没有 EOD 行']:
            td_.pop(k_)
        E._save(api, O.PROG, ost_)
        st.pop('done', None)
        st['redo5'] = '2026-12-25t'
        E._save(api, PROG, st)
    if st.get('redo3') != REDO3:
        st.pop('done', None)
        st['redo3'] = REDO3
        E._save(api, PROG, st)
    if st.get('redo2') != REDO2:     # 第二批 2019-08-30 与 Greeks 标的价没做完就被当成做完（只做了 7 / 130），在这里接着做
        st.pop('done', None)
        st['redo2'] = REDO2
        E._save(api, PROG, st)
    if st.get('redo') != REDO:
        for k in [k for k in st.get('fix', {}) if k.startswith('win|')]:
            st['fix'].pop(k)
        for k in [k for k in st.get('trades', {})]:
            st['trades'].pop(k)
        for v in st.get('adj', {}).values():
            if any('官方文件这天有数据' in str(fr.get('status')) for fr in v.get('files', {}).values()):
                v['files'] = {r: fr for r, fr in v['files'].items() if '官方文件这天有数据' not in str(fr.get('status'))}
                v.pop('status', None)
        st.pop('done', None)
        st['redo'] = REDO
        E._save(api, PROG, st)
    if st.get('done'):
        return None
    files = {}
    for it in api.list_bucket_tree(repair.BUCKET, prefix=f'{R.REMOTE}/', recursive=True):
        if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.parquet'):
            files[it.path[len(R.REMOTE) + 1:]] = int(it.size or 0)
    files1m = {r: z for r, z in files.items() if r.startswith('option_quote_1m/')}
    eod_files = {r: z for r, z in files.items() if r.startswith('option_eod/')}
    fixes = _fix_list(api, eod_files, files1m)
    recs = st.setdefault('fix', {})

    def go(official_only):
        for key, sym, d, rel, tf, win, tag, note in fixes:
            rec = recs.setdefault(key, dict(sym=sym, day=d, note=note))
            if rec.get('status') and not rec['status'].startswith('逐笔还原中'):
                continue
            if official_only and 'official' in rec:
                continue
            if time.time() > dl:
                return False
            if not rel:
                rec['status'] = '库里找不到这个月的 1 分钟文件'
                continue
            if tf == 'miss':
                info = rec.setdefault('miss_info', {})
                tf = _missing_targets(api, sym, d, O._dte(sym, rel), eod_files, info)
            if not O._zero_fix_one(api, client, log, st, PROG, rec, sym, d, f'{R.REMOTE}/{rel}', dl, targets_fn=tf, win=win,
                                   official_only=official_only, tag=tag):
                return False
        return True
    # 先做要订阅、又快的：重新请求官方（1–3 项）、逐笔成交、调整代码
    go(True)
    for sym in WIN_SYMS:
        if time.time() < dl:
            _trades_window(api, client, log, st, files, sym)
    E._save(api, PROG, st)
    for sym, d, root in ADJ:
        if time.time() > dl:
            break
        _adj_one(api, client, log, st, files, sym, d, root)
        E._save(api, PROG, st)
    # 数据逻辑核查线程列的未登记整天缺口（要订阅，排在 2019-08-30 前）
    unreg_done = time.time() < dl and unreg_check(api, client, log, st, files, dl)
    st['unreg_md'] = unreg_md(st)
    E._save(api, PROG, st)
    adjl_done = True      # 2026-12-25 停掉：调整代码取回的是旧合约，不算补好（数据逻辑核查线程复查）；省下的请求先补收盘价
    # 漏补的 667 处收盘买卖价（挑错原文件），排在最前
    rf_done = time.time() < dl and refix667(api, client, log, st, dl)
    E._save(api, PROG, st)
    # 11:18 更新的漏补清单（533 行）：只试过收盘那一刻的、13:00 提前收盘的、请求出错的
    import eodq_refix533 as R533
    rf_done = rf_done and time.time() < dl and refix667(api, client, log, st, dl, rows=R533.ROWS, key='refix2', tag='refix2',
                                                          early=frozenset(d for _, d, e in R533.ROWS if e))
    E._save(api, PROG, st)
    # 12-30 用户选另存：对不上官方收盘价的那些时点报价另存一份（要请求 ThetaData，排在前面）
    um_done = time.time() < dl and save_unmatched(api, client, log, st, dl)
    st['unmatched_md'] = unmatched_md(st)
    E._save(api, PROG, st)
    # 12-30 持仓量漏行：试请求要得回来才照清单补
    import oi_fill
    oi_done = True
    if oi_fill.probe_ok(st.get('oi_probe')) and time.time() < dl:
        st['_prog_path'] = PROG
        oi_done = oi_fill.fill(api, client, log, st, dl)
        st['oi_md'] = oi_fill.md(st)
        E._save(api, PROG, st)
    # EOD 收盘报价仍为 0 的池标的·月：试收盘前的时点
    pre_done = rf_done and time.time() < dl and preclose(api, client, log, st, dl)
    E._save(api, PROG, st)
    # 2016-10-10、2017-06-26 成交列：池标的没做完的接着做，核心 79 只也直接请求（第二批进度文件里接着记）
    ost2 = E._load(api, O.PROG, {})
    O.pool_trade_days(api, client, log, ost2, {r: z for r, z in files.items() if r.startswith('option_eod/')}, dl, include_core=True)
    E._save(api, O.PROG, ost2)
    td = ost2.get('tradeagg_done', {})
    from collections import Counter as _C
    st['trade_md'] = (f"- 2016-10-10、2017-06-26 EOD 成交列（含核心 79 只）：{len(td)} 个标的·日：" +
                      '；'.join(f'{k} {n} 个' for k, n in _C(str(v.get('status', ''))[:16] for v in td.values()).most_common()))
    trade_done = time.time() < dl
    # 第二批没做完的：2019-08-30 漏登记、Greeks EOD 标的价取错的天（进度记在第二批自己的进度文件里）
    ost = E._load(api, O.PROG, {})
    aug_done = time.time() < dl and O.aug30_and_greeks(api, client, log, ost, dl)
    st['aug30_md'] = O.aug30_md(ost)
    E._save(api, PROG, st)
    # Greeks EOD 重算前的只读探查（不请求 ThetaData）
    if 'greeks_probe' not in st and time.time() < dl:
        st['greeks_probe'] = greeks_probe(api, log, st)
        E._save(api, PROG, st)
    if st.get('greeks_dump') is None and time.time() < dl:
        import greeks_eod_rebuild as GR0
        st['greeks_dump'] = GR0.dump(api, log)
        E._save(api, PROG, st)
    # Greeks EOD 重算：用另存补上的收盘报价，对照官方达标的列才收（不请求 ThetaData）
    gr_done = False
    if time.time() < dl:
        import greeks_eod_rebuild as GR
        try:
            gr = GR.run(api, log, deadline_s=max(dl - time.time(), 0))
            gr_done = gr is None or gr.get('done', False)
            st['greeks_md'] = GR.md(E._load(api, GR.PROG, {}))
        except Exception as e:  # noqa: BLE001
            log(f'PHASEP Greeks 重算出错 {type(e).__name__}: {str(e)[:200]}')
        E._save(api, PROG, st)
    # 再逐笔还原
    finished = um_done and oi_done and gr_done and unreg_done and adjl_done and trade_done and pre_done and aug_done and go(False) and time.time() < dl and all(f'{s}|{d}|{r}' in st.get('adj', {}) and st['adj'][f'{s}|{d}|{r}'].get('status')
                                                       for s, d, r in ADJ)
    E._save(api, PROG, st)
    if not finished:
        if st.pop('_post', False):      # 有要马上回报的（持仓量试请求），没做完也先更新摘要评论
            E._save(api, PROG, st)
            return dict(done=False, md=summary(st), elapsed=round(time.time() - t0))
        return dict(done=False)
    md = summary(st)
    st.update(done=E._now(), md=md)
    _faults(api, st)
    E._save(api, PROG, st)
    return dict(md=md, elapsed=round(time.time() - t0), done=True)


def _faults(api, st):
    kf = E._load(api, O.FAULTS, dict(entries=[]))
    fl = kf.setdefault('entries', [])
    for k, v in st.get('fix', {}).items():
        if v.get('zero') and not str(v.get('status', '')).startswith('重新请求官方后都有报价') \
                and (v.get('rebuilt_contracts') or 0) < v['zero']:
            fl.append(dict(kind=f"1 分钟报价（{k.split('|')[0]}）", ds='option_quote_1m', sym=v['sym'], day=v['day'],
                           reason=v.get('status'), targets=v.get('zero'), rebuilt=v.get('rebuilt_contracts')))
    for k, v in st.get('trades', {}).items():
        if '已知故障' in str(v.get('status')):
            fl.append(dict(kind='逐笔成交 09:30–11:36 几乎没有', ds='option_trade_quote', sym=v['sym'], day=v['day'], reason=v['status']))
    for k, v in st.get('adj', {}).items():
        for rel, fr in v.get('files', {}).items():
            if '已知故障' in str(fr.get('status')) or '也没有' in str(fr.get('status')):
                fl.append(dict(kind='调整日盘中没有', ds=rel.split('/', 1)[0], sym=v['sym'], day=v['day'], root=v['root'],
                               reason=fr['status']))
    kf['updated'] = E._now()
    E._save(api, O.FAULTS, kf)


def summary(st) -> str:
    L = ['### 第三批（核查线程改过的清单，2026-12-24）', '']
    for k, v in st.get('fix', {}).items():
        extra = f"；EOD 合约 {v['miss_info'].get('eod_contracts')}、缺的里当天有成交 {v['miss_info'].get('missing_traded')}" \
            if v.get('miss_info') else ''
        L.append(f"- {k.replace('|', ' ')}：要补 {v.get('zero')} / {v.get('contracts')} 个合约（{v.get('zero_by_right')}）；"
                 f"重新请求有报价 {(v.get('official') or {}).get('zero_contracts_now_quoted')} 个；{v.get('status')}{extra}")
    for k, v in st.get('trades', {}).items():
        L.append(f"- 逐笔成交 {k.replace('|', ' ')}：{v.get('status')}")
    rr = st.get('rereg', {})
    if rr:
        L.append(f"- 调整代码取回的数据不算补好（2026-12-25 数据逻辑核查线程复查）：remapped/ {rr.get('files')} 个文件、{rr.get('entries')} 条，"
                 f"放回整天缺口清单 {rr.get('added_back')} 条；remapped/ 文件保留")
    L += st.get('unreg_md', [])
    al = st.get('adj_left', {})
    if al:
        from collections import Counter
        L.append(f"- 官方仍没有的 98 条用调整代码再试：查了 {len(al)} 条：" + '；'.join(
            f'{k} {n} 条' for k, n in Counter(str(v.get('status', ''))[:24] for v in al.values()).most_common()))
        L.append('  - 取到并存进 remapped/ 的：' + ('；'.join(f"{v['ds']} {v['sym']} {v['day']} → {v.get('root')}" for v in al.values()
                                                       if str(v.get('status', '')).startswith('用 ')) or '无'))
    if st.get('trade_md'):
        L.append(st['trade_md'])
    rf = st.get('refix', {})
    if rf:
        from collections import Counter
        L.append(f"- 漏补的 667 处收盘买卖价（按月份挑对原文件重做）：查了 {len(rf)} 个标的·月：" + '；'.join(
            f'{k} {n} 个' for k, n in Counter(str(v.get('status', ''))[:16] for v in rf.values()).most_common())
            + f"；补上 {sum(v.get('filled_rows', 0) for v in rf.values() if str(v.get('status', '')).startswith('已补'))} 行")
    rf2 = st.get('refix2', {})
    if rf2:
        from collections import Counter
        L.append(f"- 11:18 更新的漏补清单（533 行）：查了 {len(rf2)} 组：" + '；'.join(
            f'{k} {n} 组' for k, n in Counter(str(v.get('status', ''))[:16] for v in rf2.values()).most_common())
            + f"；补上 {sum(v.get('filled_rows', 0) for v in rf2.values() if str(v.get('status', '')).startswith('已补'))} 行")
    pc = st.get('preclose', {})
    if pc:
        from collections import Counter
        L.append(f"- EOD 收盘报价仍为 0 的池标的·月，试收盘前时点：查了 {len(pc)} 个：" + '；'.join(
            f'{k} {n} 个' for k, n in Counter(str(v.get('status', ''))[:14] for v in pc.values()).most_common())
            + f"；补上 {sum(v.get('filled_rows', 0) for v in pc.values() if str(v.get('status', '')).startswith('已补'))} 行")
    L += st.get('aug30_md', [])
    if st.get('greeks_md'):
        L.append(st['greeks_md'])
    if st.get('unmatched_md'):
        L.append(st['unmatched_md'])
    if st.get('oi_probe_md'):
        L.append(st['oi_probe_md'])
    if st.get('oi_md'):
        L.append(st['oi_md'])
    L.append(f"- 调整代码盘中 {len(st.get('adj', {}))} 个（标的·日）：")
    for k, v in st.get('adj', {}).items():
        L.append(f"  - {k.replace('|', ' ')}：{v.get('status')}")
    return '\n'.join(L)
