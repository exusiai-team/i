"""用 Databento（OPRA.PILLAR）补 ThetaData 自己没有的整天缺口（2026-12-22）。

只在有 DATABENTO_API_KEY 时真跑；没有就 --selftest 用假数据把整条流程跑一遍（不碰 Databento、不碰 Hugging Face）。
流程：
  1. 读 bucket 补漏清单（_meta/repair/remaining.json），每条按数据类型定 Databento 能不能补、补成什么：
       持仓量 option-oi → statistics（OPEN_INTEREST），与 ThetaData 同口径（OPRA 每天早上发布的前一交易日收盘持仓）→ 原规格；
       EOD → ohlcv-1d + cbbo-1m 只能拼出较粗的版本（没有 17:15 报告时的 NBBO、交易所 / 条件码、成交笔数）→ 只报价，不下；
       1 分钟报价 → cbbo-1m（2023-03-28 前由抽样数据生成，没有交易所 / 条件码）→ 较粗，只报价，不下；
       1 秒报价、成交+报价、Greeks → 2023-03-28 前 Databento 没有对应数据（cbbo-1s / tcbbo 不提供，没有 Greeks）→ 补不了。
  2. 逐（标的·日）查覆盖（symbology.resolve 看 OPRA 那天有没有这只的合约）和价格（metadata.get_cost），
     原规格要下的加上验证日的总价不超过 DATABENTO_BUDGET_USD（默认 100，新账户送 125）才下载，超了就停、只出报告。
  3. 验证：同一标的最近一个 ThetaData 有持仓量的日子，Databento 同样取一遍，逐合约比对持仓量；
     两种日期对齐（发布日 = ThetaData 的 date / 前一交易日）都算，取一致率高的；一致率 < MIN_MATCH 不收。
  4. 收下的写 external/databento/<与官方文件同路径>（只含补的那几天，列与官方原始响应一致），旁边 .json 记来源、请求、验证；
     上传 Hugging Face 后读回逐条核对行数。官方文件、补漏清单都不动。
结果打一行 DATABENTO {json}，汇总写 GITHUB_STEP_SUMMARY 和 issue #10 评论（<!-- databento-fill -->）。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

DATASET = 'OPRA.PILLAR'
PREFIX = 'external/databento'
MIN_MATCH = 0.99
OI_STAT = 9                     # databento.StatType.OPEN_INTEREST
MARK = '<!-- databento-fill -->'

PLAN = {
    'option-oi': ('statistics', '原规格'),
    'option-eod': ('ohlcv-1d+cbbo-1m', '较粗：没有 17:15 报告时的 NBBO、交易所 / 条件码和成交笔数'),
    'option-quote': ('cbbo-1m', '较粗：2023-03-28 前由抽样数据生成，没有交易所 / 条件码'),
    'option-quote-band': (None, '补不了：2023-03-28 前没有 1 秒报价（cbbo-1s）'),
    'option-trade-quote': (None, '补不了：2023-03-28 前没有成交时刻的 NBBO（tcbbo）'),
    'option-greeks1': (None, '补不了：Databento 没有 Greeks'),
    'option-greeks-eod': (None, '补不了：Databento 没有 Greeks'),
}


def sym_of(rel: str) -> str:
    return rel.split('/')[1].split('=', 1)[1]


def osi(s: str):
    """OCC / OSI 21 位代码 → (根, 到期日, C/P, 行权价)。"""
    s = s.ljust(21)
    return s[:6].strip(), date(2000 + int(s[6:8]), int(s[8:10]), int(s[10:12])), s[12], int(s[13:21]) / 1000


def prev_weekday(d: date, n: int = 1) -> date:
    x = d
    for _ in range(n):
        x -= timedelta(days=1)
        while x.weekday() >= 5:
            x -= timedelta(days=1)
    return x


class Env:
    """真跑：Databento 客户端 + bucket；自测：假的两个。"""

    def __init__(self, db, api, T, repair, work: Path, log=print):
        self.db, self.api, self.T, self.repair, self.work, self.log = db, api, T, repair, work, log


def coverage(env: Env, sym: str, d: date) -> int | str:
    try:
        r = env.db.symbology.resolve(dataset=DATASET, symbols=[f'{sym}.OPT'], stype_in='parent',
                                     stype_out='instrument_id', start_date=d, end_date=d + timedelta(days=1))
        res = r.get('result', {}) if isinstance(r, dict) else {}
        return sum(len(v) for v in res.values()) if res else 0
    except Exception as e:  # noqa: BLE001
        return f'{type(e).__name__}: {str(e)[:100]}'


def cost(env: Env, sym: str, d: date, schema: str) -> float | str:
    try:
        return float(env.db.metadata.get_cost(dataset=DATASET, symbols=[f'{sym}.OPT'], schema=schema, stype_in='parent',
                                              start=d, end=d + timedelta(days=1)))
    except Exception as e:  # noqa: BLE001
        return f'{type(e).__name__}: {str(e)[:100]}'


def oi_frame(env: Env, sym: str, d: date):
    """Databento statistics 里这一天发布的持仓量 → polars：expiration, strike, right, open_interest, ms_of_day, pub_date。"""
    import polars as pl
    st = env.db.timeseries.get_range(dataset=DATASET, symbols=[f'{sym}.OPT'], schema='statistics', stype_in='parent',
                                     start=d, end=d + timedelta(days=1))
    df = st.to_df()
    if hasattr(df, 'reset_index'):
        df = df.reset_index()
    df = pl.from_pandas(df) if not isinstance(df, pl.DataFrame) else df
    if df.is_empty():
        return df
    df = df.filter(pl.col('stat_type') == OI_STAT)
    rows = []
    for r in df.select('symbol', 'quantity', 'ts_event').iter_rows():
        root, e, cp, k = osi(r[0])
        ts = r[2]
        if not isinstance(ts, datetime):
            ts = datetime.fromtimestamp(int(ts) / 1e9, tz=timezone.utc)
        et = ts.astimezone(_ET())
        rows.append(dict(root=root, expiration=e, right=cp, strike=k, open_interest=int(r[1]),
                         ms_of_day=(et.hour * 3600 + et.minute * 60 + et.second) * 1000 + et.microsecond // 1000,
                         pub_date=et.date()))
    return pl.DataFrame(rows)


def _ET():
    from zoneinfo import ZoneInfo
    return ZoneInfo('America/New_York')


def thetadata_day(env: Env, rel: str, d: date):
    """官方文件里某一天的持仓量（从 bucket 下回来）。"""
    import polars as pl
    q = env.work / 'td' / rel
    q.parent.mkdir(parents=True, exist_ok=True)
    if not q.exists():
        env.api.download_bucket_files(env.repair.BUCKET, [(f'{env.repair.R.REMOTE}/{rel}', q)], raise_on_missing_files=True)
    v = d.year * 10000 + d.month * 100 + d.day
    df = pl.read_parquet(q)
    return df, df.filter(pl.col('date').cast(pl.Int64) == v)


def match_oi(td, dbf) -> tuple[float, int, int]:
    """逐合约对照：ThetaData 当天每个合约在 Databento 里找同（到期日，C/P，行权价），持仓量相等的比例。"""
    import polars as pl
    if td.is_empty() or dbf.is_empty():
        return 0.0, td.height, dbf.height
    a = td.select(pl.col('expiration').cast(pl.String).str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64).alias('e'),
                  pl.col('right').cast(pl.String).str.slice(0, 1).alias('r'),
                  (pl.col('strike').cast(pl.Float64) * 1000).round().cast(pl.Int64).alias('k'),
                  pl.col('open_interest').cast(pl.Int64).alias('oi'))
    b = dbf.select((pl.col('expiration').dt.year().cast(pl.Int64) * 10000 + pl.col('expiration').dt.month().cast(pl.Int64) * 100
                    + pl.col('expiration').dt.day().cast(pl.Int64)).alias('e'),
                   pl.col('right').alias('r'), (pl.col('strike') * 1000).round().cast(pl.Int64).alias('k'),
                   pl.col('open_interest').alias('oi_db'))
    j = a.join(b, on=['e', 'r', 'k'], how='left')
    return round(j.select((pl.col('oi') == pl.col('oi_db')).fill_null(False).mean()).item(), 4), a.height, b.height


def to_template(dbf, template, d: date, sym: str, max_dte: int | None):
    """Databento 持仓量 → 官方原始响应的列（官方没有对应值的列留空）。"""
    import polars as pl
    x = dbf
    if max_dte is not None:
        x = x.filter((pl.col('expiration') - pl.lit(d)).dt.total_days() <= max_dte)
    x = x.filter(pl.col('expiration') >= pl.lit(d))
    v = d.year * 10000 + d.month * 100 + d.day
    cols = {}
    for c, t in template.schema.items():
        if c == 'date':
            cols[c] = pl.lit(v).cast(t)
        elif c == 'symbol':
            cols[c] = pl.lit(sym).cast(t)
        elif c == 'expiration':
            cols[c] = (pl.col('expiration').dt.year().cast(pl.Int64) * 10000 + pl.col('expiration').dt.month().cast(pl.Int64) * 100
                       + pl.col('expiration').dt.day().cast(pl.Int64)).cast(t)
        elif c == 'strike':
            cols[c] = pl.col('strike').cast(t)
        elif c == 'right':
            cols[c] = pl.col('right').cast(t)
        elif c == 'open_interest':
            cols[c] = pl.col('open_interest').cast(t)
        elif c == 'ms_of_day':
            cols[c] = pl.col('ms_of_day').cast(t)
        else:
            cols[c] = pl.lit(None).cast(t)
    return x.select(**cols).select(list(template.columns))


def run(env: Env, budget: float, dry: bool = False) -> dict:
    import polars as pl
    t0 = time.time()
    state = env.repair.load_state(env.api, env.log)
    plan = defaultdict(list)            # 归类 → [(rel, day)]
    for t in state:
        name = t['rel'].rsplit('/', 1)[1][:-len('.parquet')]
        ep = env.T._parse_name(sym_of(t['rel']), name)[0]
        schema, how = PLAN.get(ep, (None, f'补不了：{ep} 没有对应数据'))
        plan[how].append((t['rel'], t['days'][0], ep, schema))
    out = dict(plan={k: len(v) for k, v in plan.items()})
    env.log('DATABENTO 归类 ' + json.dumps(out['plan'], ensure_ascii=False))
    try:
        out['range'] = env.db.metadata.get_dataset_range(dataset=DATASET)
    except Exception as e:  # noqa: BLE001
        out['range'] = f'{type(e).__name__}: {str(e)[:120]}'
    # 覆盖与价格：每个（标的·日）一次；原规格（持仓量）另加验证日
    todo = plan.get('原规格', [])
    sd = sorted({(sym_of(r), d) for r, d, _, _ in todo})
    cov, price = {}, {}
    for sym, d in sd:
        dd = date.fromisoformat(d)
        cov[(sym, d)] = coverage(env, sym, dd)
        price[(sym, d, 'statistics')] = cost(env, sym, dd, 'statistics')
        v = prev_weekday(dd)
        price[(sym, str(v), 'statistics')] = cost(env, sym, v, 'statistics')
    coarse = {}
    for how, items in plan.items():
        if how.startswith('较粗'):
            for sym, d in sorted({(sym_of(r), d) for r, d, _, _ in items}):
                for sch in ('ohlcv-1d', 'cbbo-1m') if '17:15' in how else ('cbbo-1m',):
                    coarse[(sym, d, sch)] = cost(env, sym, date.fromisoformat(d), sch)
    num = lambda v: v if isinstance(v, float) else 0.0          # noqa: E731
    need = sum(num(v) for v in price.values())
    info = sum(num(v) for v in coarse.values())
    out.update(cost_exact=round(need, 4), cost_coarse_info=round(info, 4),
               coverage={f'{s} {d}': c for (s, d), c in cov.items()},
               price_err=[f'{k}: {v}' for k, v in {**price, **coarse}.items() if not isinstance(v, float)][:20])
    env.log(f'DATABENTO 原规格（持仓量）连验证日要 ${need:.2f}；较粗的（只报价不下）${info:.2f}；预算 ${budget:.2f}')
    if dry or need > budget:
        out['stopped'] = '只查价，没下载' if dry else f'超出预算（${need:.2f} > ${budget:.2f}），没下载'
        return out
    # 下载、验证、写出
    recs, files = [], defaultdict(list)
    for rel, d, ep, _ in todo:
        sym, dd = sym_of(rel), date.fromisoformat(d)
        rec = dict(rel=rel, day=d, sym=sym)
        c = cov.get((sym, d))
        if c == 0:
            rec['status'] = 'Databento 那天也没有这只的合约'
            recs.append(rec)
            continue
        try:
            whole, _ = thetadata_day(env, rel, dd)
            # 验证日：往前找 ThetaData 有持仓量的工作日（最多 10 个）
            v, best = dd, None
            for _ in range(10):
                v = prev_weekday(v)
                tdv = whole.filter(pl.col('date').cast(pl.Int64) == v.year * 10000 + v.month * 100 + v.day)
                if tdv.height:
                    break
            else:
                tdv = None
            dbd = oi_frame(env, sym, dd)
            if tdv is not None and tdv.height:
                a1 = oi_frame(env, sym, v)                              # 发布日 = ThetaData 的 date
                a2 = oi_frame(env, sym, v + timedelta(days=1))          # 发布日晚一天
                m1, m2 = match_oi(tdv, a1)[0], match_oi(tdv, a2)[0]
                best = max(m1, m2)
                rec.update(check_day=str(v), match_same_day=m1, match_next_day=m2, check_rows=tdv.height)
                if m2 > m1:
                    dbd = oi_frame(env, sym, dd + timedelta(days=1))
                    rec['align'] = '发布日晚一天'
            if best is None:
                rec['status'] = '附近没有 ThetaData 持仓量可验证，不收'
            elif best < MIN_MATCH:
                rec['status'] = f'验证日逐合约一致率 {best} 低于 {MIN_MATCH}，不收'
            elif dbd.is_empty():
                rec['status'] = 'Databento 这天没有持仓量'
            else:
                params = env.T._parse_name(sym, rel.rsplit('/', 1)[1][:-len('.parquet')])[1]
                rows = to_template(dbd, whole.head(0), dd, sym, params.get('max_dte'))
                rec.update(rows=rows.height, status='已补（Databento）')
                files[rel].append((rec, rows))
        except Exception as e:  # noqa: BLE001
            rec['status'] = f'出错 {type(e).__name__}: {str(e)[:150]}'
        recs.append(rec)
        env.log('DATABENTO ' + json.dumps(rec, ensure_ascii=False, default=str))
    add, now = [], datetime.now(timezone.utc).isoformat(timespec='seconds')
    for rel, rs in files.items():
        df = pl.concat([x for _, x in rs]).sort([c for c in ('date', 'expiration', 'right', 'strike') if c in rs[0][1].columns])
        f = env.work / 'out' / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        df.write_parquet(f, compression='zstd', compression_level=19)
        meta = dict(source='Databento OPRA.PILLAR statistics（OPEN_INTEREST）', created=now,
                    note='ThetaData 这些日子没有持仓量；本文件来自 Databento，不是 ThetaData 的数据，官方文件未改动。'
                         '官方没有对应值的列留空。2023-03-28 前 Databento 的 OPRA 数据由抽样数据生成。',
                    entries=[r for r, _ in rs])
        (f.parent / (f.name + '.json')).write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
        add += [(str(f), f'{PREFIX}/{rel}'), (str(f.parent / (f.name + '.json')), f'{PREFIX}/{rel}.json')]
    if add:
        env.api.batch_bucket_files(env.repair.BUCKET, add=add)
    readback = []
    for rel, rs in files.items():
        q = env.work / 'check' / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        try:
            env.api.download_bucket_files(env.repair.BUCKET, [(f'{PREFIX}/{rel}', q)], raise_on_missing_files=True)
            got = pl.read_parquet(q)
            for r, rows in rs:
                v = int(r['day'].replace('-', ''))
                n = got.filter(pl.col('date').cast(pl.Int64) == v).height
                if n != r['rows']:
                    readback.append(f"{rel.rsplit('/', 1)[1]} {r['day']}：远端 {n} ≠ {r['rows']}")
        except Exception as e:  # noqa: BLE001
            readback.append(f"{rel.rsplit('/', 1)[1]}：读回出错 {type(e).__name__}: {str(e)[:100]}")
    st = defaultdict(int)
    for r in recs:
        st[r['status'].split('（')[0].split(' ')[0]] += 1
    out.update(records=recs, files=len(files), stat=dict(st), readback=readback, elapsed=round(time.time() - t0))
    return out


def render(out: dict, selftest: bool) -> str:
    lines = [f"### Databento 补整天缺口{'（自测：假数据，没碰 Databento 和 Hugging Face）' if selftest else ''}", '']
    lines.append('**清单按数据类型归类**')
    lines += [f'- {k}：{n} 条' for k, n in out['plan'].items()]
    lines.append('')
    lines.append(f"- 原规格（持仓量）连验证日要 ${out.get('cost_exact')}；较粗的只报价不下：${out.get('cost_coarse_info')}")
    nocov = [k for k, v in out.get('coverage', {}).items() if v == 0]
    if nocov:
        lines.append(f"- Databento 那天也没有合约的（标的·日）：{len(nocov)} 个（{'、'.join(nocov[:20])}）")
    if out.get('stopped'):
        lines.append(f"- **{out['stopped']}**")
    if 'stat' in out:
        lines += [f'- {k}：{n}' for k, n in out['stat'].items()]
        lines.append(f"- 写进 {out['files']} 个文件（bucket {PREFIX}/）；读回核对："
                     + ('全部一致' if not out['readback'] else f"{len(out['readback'])} 条不一致：{out['readback'][:3]}"))
        ok = [r for r in out['records'] if r.get('status', '').startswith('已补')]
        if ok:
            ms = sorted(max(r.get('match_same_day', 0), r.get('match_next_day', 0)) for r in ok)
            lines.append(f'- 验证日逐合约一致率：最低 {ms[0]}，中位 {ms[len(ms) // 2]}')
    if out.get('price_err'):
        lines.append(f"- 查价出错：{out['price_err'][:3]}")
    return '\n'.join(lines)


# ------------------------------------------------------------------ 自测（没有密钥时）
def selftest() -> dict:
    import tempfile

    import polars as pl
    import run as R
    T = R.T
    tmp = Path(tempfile.mkdtemp())

    class Repair:
        BUCKET = 'fake'

    Repair.R = R
    rel_oi = 'option_oi/underlying=IWM/year=2019/IWM_oi_dte120_201901-201912.parquet'
    rel_eod = 'option_eod/underlying=SQQQ/year=2019/SQQQ_eod_dte120_201901-201912.parquet'
    rel_tq = 'option_trade_quote/underlying=SQQQ/year=2019/month=8/SQQQ_tq_0930-1615_dteNone_201908.parquet'
    state = [{'rel': rel_oi, 'days': ['2019-02-06']}, {'rel': rel_eod, 'days': ['2019-08-27']},
             {'rel': rel_tq, 'days': ['2019-08-27']}]
    td = pl.DataFrame({'symbol': ['IWM'] * 4, 'ms_of_day': [23400000] * 4, 'open_interest': [10, 20, 30, 40],
                       'date': [20190205, 20190205, 20190207, 20190207], 'expiration': [20190215] * 4,
                       'strike': [150.0, 155.0, 150.0, 155.0], 'right': ['C', 'P', 'C', 'P']})
    store = {}
    bucket_files = {f'{R.REMOTE}/{rel_oi}': td}

    class API:
        def download_bucket_files(self, b, pairs, **k):
            for r, q in pairs:
                Path(q).parent.mkdir(parents=True, exist_ok=True)
                if r in bucket_files:
                    bucket_files[r].write_parquet(q)
                elif r in store:
                    Path(q).write_bytes(store[r])
                elif k.get('raise_on_missing_files'):
                    raise FileNotFoundError(r)

        def batch_bucket_files(self, b, add=None, **k):
            for l, r in add:
                store[r] = Path(l).read_bytes()

    class DB:
        class symbology:
            @staticmethod
            def resolve(**k):
                return {'result': {'IWM.OPT': [{'s': 1}, {'s': 2}]}}

        class metadata:
            @staticmethod
            def get_cost(**k):
                return 0.01

            @staticmethod
            def get_dataset_range(**k):
                return {'start': '2013-04-01', 'end': '2026-12-21'}

        class timeseries:
            @staticmethod
            def get_range(**k):
                d = k['start']
                oi = {date(2019, 2, 5): (10, 20), date(2019, 2, 6): (12, 22), date(2019, 2, 7): (30, 40)}.get(d, (1, 2))

                class S:
                    def to_df(self):
                        ts = datetime(d.year, d.month, d.day, 11, 30, tzinfo=timezone.utc)
                        return pl.DataFrame({'symbol': ['IWM   190215C00150000', 'IWM   190215P00155000', 'IWM   190215C00150000'],
                                             'quantity': [oi[0], oi[1], 999], 'stat_type': [OI_STAT, OI_STAT, 1],
                                             'ts_event': [ts, ts, ts]})
                return S()

    env = Env(DB(), API(), T, Repair, tmp, log=print)
    Repair.load_state = staticmethod(lambda api, log: state)
    out = run(env, budget=100)
    assert out['plan'], out
    ok = [r for r in out['records'] if r['status'].startswith('已补')]
    assert len(ok) == 1 and ok[0]['rows'] == 2, out['records']
    assert not out['readback'], out['readback']
    got = pl.read_parquet(__import__('io').BytesIO(store[f'{PREFIX}/{rel_oi}']))
    assert got['open_interest'].to_list() == [12, 22] and got.columns == td.columns, got
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--dry', action='store_true', help='只查覆盖和价格，不下载')
    ap.add_argument('--report', action='store_true')
    a = ap.parse_args(argv)
    key = os.environ.get('DATABENTO_API_KEY', '').strip()
    if a.selftest or not key:
        out = selftest()
        md = render(out, True) + ('\n\n没有 DATABENTO_API_KEY，只跑了自测。' if not key else '')
    else:
        import databento as dbm

        import repair
        import run as R
        env = Env(dbm.Historical(key), R.api(), R.T, repair, repair.WORK / 'databento')
        out = run(env, budget=float(os.environ.get('DATABENTO_BUDGET_USD', '100')), dry=a.dry)
        md = render(out, False)
    print(md, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(md + '\n')
    if a.report:
        import cloud
        cloud.log_append(md, MARK, '补漏缺口 · Databento 补数（只在有密钥时下载）', replace=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
