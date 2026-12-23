"""部分缺失（逐合约·日）用 tick 逐笔报价还原 1 分钟 / 1 秒报价（2026-12-22，用户要从根上补）。

根因（diag_gaps 2026-12-22a/b 的原始返回）：这些合约·日在服务端的汇总报价（1m、1h、整到期日 1m）报
gRPC Internal "Corrupt FIT data" 或 InvalidArgument，重试同一请求必然再错；但同一合约·日的 tick 逐笔报价拿得到。
官方汇总规则是「每个时刻点取该时刻（含）以前最后一笔报价」（docs：the quote for each interval represents the last quote at
the interval's timestamp；相邻正常日逐值对照：AMZN、NVDA、TSLA 100%，多数 99.7%，指数期权约 95–96%）。

还原的数据和官方数据分开放：bucket 上 rebuilt/<与官方文件同路径>（只含还原的合约·日，列与官方原始响应一致），
旁边 .json 逐条记来源、请求、还原规则、相邻正常日逐值一致率。官方文件、补漏清单一概不动（清单里的条目照旧每轮重试官方）。
每条先在相邻正常日用同样方法还原、和官方 1m 逐值对照，一致率写进记录；全列一致率低于 MIN_MATCH 的不收（记原因）。"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import repair

R, T = repair.R, repair.T
PREFIX = 'rebuilt'
INDEX = f'{PREFIX}/_index.json'
MIN_MATCH = 0.95
TIMEOUT_MS = 120_000
QCOLS = ('bid', 'ask', 'bid_size', 'ask_size', 'bid_exchange', 'ask_exchange', 'bid_condition', 'ask_condition')
STEP_MS = {'1m': 60_000, '1s': 1_000, '5s': 5_000, '10s': 10_000, '30s': 30_000, '5m': 300_000}


def ds(d: date) -> str:
    return d.strftime('%Y%m%d')


def prev_weekday(d: date) -> date:
    x = d - timedelta(days=1)
    while x.weekday() >= 5:
        x -= timedelta(days=1)
    return x


def grid(params: dict) -> list[int]:
    st, en = params.get('start', '0930'), params.get('end', '1600')
    a = (int(st[:2]) * 3600 + int(st[2:]) * 60) * 1000
    b = (int(en[:2]) * 3600 + int(en[2:]) * 60) * 1000
    step = STEP_MS[params.get('interval', '1m')]
    return list(range(a, b + 1, step))


CONST = ('date', 'symbol', 'expiration', 'strike', 'right')


def asof(tick, ms: list[int], template, fill_open: bool = True):
    """每个时刻点取 tick 里 ms_of_day ≤ 该时刻的最后一笔；按合约（right、strike、expiration）分别取；列和顺序照官方响应。
    当天在该时刻以前还没有报价的时刻点（多是 09:30 那一行）：官方 1 分钟照样出这一行，报价列全是 0（"没有价格"，
    DOWNLOAD.md 四的超集核验：服务端在首笔报价前填空）。fill_open=True 照官方补这一行（合约列照抄、其余列 0），
    记在 dropped 里（补了几行）；False 是旧行为，不收这一行（2026-12-22 第一批还原就是这样，43 个合约·日从 09:31 开始）。"""
    import polars as pl
    keys = [c for c in ('expiration', 'strike', 'right') if c in tick.columns]
    out = []
    groups = tick.partition_by(keys, maintain_order=True) if keys else [tick]
    probe = next(c for c in ('bid', 'delta', 'implied_vol') + tuple(tick.columns) if c in tick.columns and c not in
                 ('ms_of_day',) + CONST)
    dropped = 0
    for g in groups:
        g = g.sort('ms_of_day', maintain_order=True)
        base = pl.DataFrame({'ms_of_day': ms}, schema={'ms_of_day': g.schema['ms_of_day']})
        j = base.join_asof(g, on='ms_of_day', strategy='backward')
        miss = j[probe].is_null()
        n = int(miss.sum())
        if n:
            dropped += n
            if fill_open and g.height:
                fills = []
                for c in j.columns:
                    if c == 'ms_of_day':
                        continue
                    if c in CONST:
                        fills.append(pl.col(c).fill_null(g[c][0]))
                    elif j.schema[c].is_numeric():
                        fills.append(pl.col(c).fill_null(0))
                j = j.with_columns(fills)
            else:
                j = j.filter(~miss)
        out.append(j)
    res = pl.concat(out) if out else tick.clear()
    res = res.filter(pl.col(probe).is_not_null())
    return res.select(template.columns).cast(template.schema), dropped


def match(official, rebuilt) -> float:
    import polars as pl
    keys = ['ms_of_day'] + [c for c in ('expiration', 'strike', 'right') if c in official.columns]
    cols = [c for c in official.columns if c not in keys and c not in ('date', 'symbol') and c in rebuilt.columns]
    j = official.select(keys + cols).join(rebuilt.select(keys + cols), on=keys, how='left', suffix='_r')
    if not j.height:
        return 0.0
    m = pl.lit(True)
    for c in cols:
        m = m & ((pl.col(c) == pl.col(f'{c}_r')).fill_null(False))
    return round(j.select(m.mean()).item(), 4)


class Rebuilder:
    def __init__(self, client, log=print):
        self.c, self.md, self.log = client, client._raw_md, log

    kind = 'quote'

    def quote(self, sym, e, d, kk, rt, interval, st=None, en=None):
        kw = dict(interval=interval, date=ds(d), strike=kk, right=rt, timeout_ms=TIMEOUT_MS)
        if st:
            kw.update(start_time=st, end_time=en)
        fn = self.md.option_history_greeks_first_order if self.kind == 'greeks1' else self.md.option_history_quote
        return self.c._df(fn(sym, ds(e), **kw))

    def tick(self, sym, e, d, kk, rt, params):
        """tick 逐笔：先从 00:00 起要（开盘那一刻要用到开盘前最后一笔），服务端不收再用默认时间窗。"""
        en = T._hms(params.get('end', '1600'))
        try:
            return self.quote(sym, e, d, kk, rt, 'tick', '00:00:00', en), '00:00–' + en
        except Exception as ex:  # noqa: BLE001
            if T._kind(ex) == 'nodata':
                raise
            return self.quote(sym, e, d, kk, rt, 'tick'), '默认时间窗'

    def one(self, g: dict) -> dict:
        sym = g['rel'].split('/')[1].split('=', 1)[1]
        name = g['rel'].rsplit('/', 1)[1]
        ep, params, _ = T._parse_name(sym, name[:-len('.parquet')])
        rec = dict(rel=g['rel'], date=g['date'], expiration=g.get('expiration'), right=g.get('right'),
                   strike=g.get('strike'), ep=ep)
        if ep not in ('option-quote', 'option-quote-band', 'option-greeks1') or not g.get('expiration'):
            rec['status'] = f'不还原：{ep} 没有还原规则或条目没有到期日'
            return rec
        if ep == 'option-greeks1':     # 官方 Terminal 实测（2026-12-22）：Greeks 一阶 1m 报数据损坏，tick 拿得到，同样按时刻点取
            self = __import__('copy').copy(self)
            self.kind = 'greeks1'
        params = dict(params)
        if ep == 'option-quote-band':
            params.setdefault('interval', '1s')
        if params.get('interval') not in STEP_MS:
            rec['status'] = f"不还原：间隔 {params.get('interval')} 没有还原规则"
            return rec
        d, e = date.fromisoformat(g['date']), date.fromisoformat(g['expiration'])
        rt = {'C': 'call', 'P': 'put', 'call': 'call', 'put': 'put'}.get(g.get('right'), 'both')
        if ep == 'option-quote-band':
            rt = 'both'
        kk = f"{float(g['strike']):.3f}"
        st, en = T._hms(params.get('start', '0930')), T._hms(params.get('end', '1600'))
        ms = grid(params)
        # 1) 相邻正常日验证：先往前 3 个工作日，再往后 3 个（不超过到期日），取第一个官方 1m 拿得到的日子
        cands, x = [], d
        for _ in range(3):
            x = prev_weekday(x)
            cands.append(x)
        x = d
        for _ in range(3):
            x = x + timedelta(days=1)
            while x.weekday() >= 5:
                x = x + timedelta(days=1)
            if x <= e:
                cands.append(x)
        off = None
        errs = []
        for v in cands:
            try:
                off = self.quote(sym, e, v, kk, rt, params['interval'], st, en)
                tk, how = self.tick(sym, e, v, kk, rt, params)
                rb, _ = asof(tk, ms, off)
                rec.update(check_day=str(v), check_rows=off.height, check_match=match(off, rb), tick_window=how)
                break
            except Exception as ex:  # noqa: BLE001
                errs.append(f'{v}：{T._kind(ex)} {type(ex).__name__}: {str(ex)[:80]}')
        if errs:
            rec['check_err'] = errs[:6]
        # 2) 缺的那天：官方仍报错就还原
        try:
            self.quote(sym, e, d, kk, rt, params['interval'], st, en)
            rec['status'] = '官方现在拿得到了，不还原（交给补漏）'
            return rec
        except Exception as ex:  # noqa: BLE001
            rec['official_err'] = f'{T._kind(ex)} {type(ex).__name__}: {str(ex)[:160]}'
        try:
            tk, how = self.tick(sym, e, d, kk, rt, params)
        except Exception as ex:  # noqa: BLE001
            rec['status'] = f'tick 也拿不到：{T._kind(ex)} {type(ex).__name__}: {str(ex)[:120]}'
            return rec
        if 'check_match' not in rec:
            rec['status'] = '没有相邻正常日可验证，不收'
            return rec
        if rec['check_match'] < MIN_MATCH:
            rec['status'] = f"相邻正常日逐值一致率 {rec['check_match']} 低于 {MIN_MATCH}，不收"
            return rec
        template = off.head(0) if off is not None else tk.head(0)
        rb, dropped = asof(tk, ms, template)
        rec.update(tick_rows=tk.height, rows=rb.height, dropped_points=dropped, method=f'{self.kind} tick({how}) 按时刻点取含该时刻以前最后一笔',
                   status='已还原')
        rec['_df'] = rb
        return rec


def run(api, client, log=print, deadline_s: float = 1500) -> dict:
    """对 bucket 补漏清单（gaps.json）的每条部分缺失试还原；按官方文件分组写 rebuilt/<rel>，记录写 rebuilt/<rel>.json 和总索引。"""
    import polars as pl
    t0 = time.time()
    p = repair.WORK / 'gaps_rebuild.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    api.download_bucket_files(repair.BUCKET, [(repair.GAPS_STATE, p)], raise_on_missing_files=True)
    gaps = json.loads(p.read_text(encoding='utf-8'))
    rb = Rebuilder(client, log)
    from concurrent.futures import ThreadPoolExecutor

    def go(g):
        if time.time() - t0 > deadline_s:
            return dict(rel=g['rel'], date=g['date'], status='到时没做')
        try:
            return rb.one(g)
        except Exception as ex:  # noqa: BLE001
            return dict(rel=g['rel'], date=g['date'], status=f'出错 {type(ex).__name__}: {str(ex)[:150]}')
    recs = []
    with ThreadPoolExecutor(4) as ex:
        for r in ex.map(go, sorted(gaps, key=lambda g: (g['rel'], g['date']))):
            recs.append(r)
            log('REBUILD ' + json.dumps({k: v for k, v in r.items() if k != '_df'}, ensure_ascii=False, default=str))
    by = defaultdict(list)
    for r in recs:
        if r.get('status') == '已还原':
            by[r['rel']].append(r)
    add, now = [], datetime.now(timezone.utc).isoformat(timespec='seconds')
    out = repair.WORK / 'rebuilt'
    for rel, rs in by.items():
        df = pl.concat([r['_df'] for r in rs], how='vertical').sort(
            [c for c in ('date', 'ms_of_day', 'expiration', 'right', 'strike') if c in rs[0]['_df'].columns])
        f = out / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        T._atomic_parquet(df, f, T.PARQUET)
        meta = dict(note='ThetaData 汇总报价对这些合约·日报服务端数据损坏；本文件由同一合约·日的 tick 逐笔报价还原，'
                         '不是官方汇总值。官方文件未改动。', created=now,
                    rule='每个时刻点取 ms_of_day ≤ 该时刻的最后一笔 tick 报价（官方 interval 规则：last quote at the interval timestamp）',
                    entries=[{k: v for k, v in r.items() if k != '_df'} for r in rs])
        (f.parent / (f.name + '.json')).write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
        add += [(str(f), f'{PREFIX}/{rel}'), (str(f.parent / (f.name + '.json')), f'{PREFIX}/{rel}.json')]
    idx = out / '_index.json'
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text(json.dumps(dict(created=now, entries=[{k: v for k, v in r.items() if k != '_df'} for r in recs]),
                              ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    add.append((str(idx), INDEX))
    for i in range(0, len(add), 200):
        api.batch_bucket_files(repair.BUCKET, add=add[i:i + 200])
    # 上传后逐个核对远端大小
    info = {x.path: x.size for x in api.get_bucket_paths_info(repair.BUCKET, [r for _, r in add])}
    bad = [r for l, r in add if info.get(r) != __import__('os').path.getsize(l)]
    # 读回核对：每个还原文件从 bucket 下回来，逐条看行数、合约、日子都对
    readback = []
    for rel, rs in by.items():
        q = repair.WORK / 'rebuilt_check' / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        try:
            api.download_bucket_files(repair.BUCKET, [(f'{PREFIX}/{rel}', q)], raise_on_missing_files=True)
            got = pl.read_parquet(q)
            for r in rs:
                v = int(r['date'].replace('-', ''))
                f = got.filter(pl.col('date') == v)
                if 'strike' in got.columns:
                    f = f.filter((pl.col('strike').cast(pl.Float64) - float(r['strike'])).abs() < 1e-6)
                if f.height != r['rows']:
                    readback.append(f"{rel.rsplit('/', 1)[1]} {r['date']}：远端 {f.height} 行 ≠ 还原 {r['rows']} 行")
        except Exception as ex:  # noqa: BLE001
            readback.append(f"{rel.rsplit('/', 1)[1]}：读回出错 {type(ex).__name__}: {str(ex)[:100]}")
        finally:
            q.unlink(missing_ok=True)
    st = defaultdict(int)
    for r in recs:
        s = r.get('status', '')
        st[s.split('：')[0].split(' ')[0] if not s.startswith('相邻') else '相邻正常日一致率不够'] += 1
    return dict(records=recs, files=len(by), stat=dict(st), upload_bad=bad, readback=readback,
                checked=sum(len(v) for v in by.values()), elapsed=round(time.time() - t0))
