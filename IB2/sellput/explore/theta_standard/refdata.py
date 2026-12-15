"""B13 参考数据（issue #10，2026-12-15 用户定）：利率补到 2016 年起，79 只里股票与 ETF 的分红、拆股记录（thetadatadx 0.11.0 新接口）。
cloud.py 走到占位批 B13 时起本脚本做子进程（占 ThetaData 会话），全部约 150 个小请求。
python -B IB2/sellput/explore/theta_standard/refdata.py [--plan]      --plan 只列要下的代号，不联网 ThetaData

- 先小量试：利率请求 SOFR 2016-01 一个月，分红、拆股各请求 AAPL 全段。服务端回无权限（订阅不够）就记 denied、这一类不再往下请求；
  帐号利率是 FREE 档，2026-10-16 探针时 2024 年以前被拒，所以利率很可能拿不到，股票也是 Free 档。
- 利率：12 个代号（thetaref.RATES）整段 2016-01-01 → 最近完整交易日。只有最早一天早于 2024-01-01（即真补到了更早的）才写文件，
  覆盖 bucket extra/ref/rate/<SYM>_rate_eod.parquet（原文件是 2024 年起，新文件是它的超集，列与 thetaref 相同）。
- 分红、拆股：ETF + 个股 + 新增 10 只（不含指数），2016-01-01 → 最近完整交易日，原生列原样，
  写 extra/ref/dividend/<SYM>_dividend.parquet、extra/ref/split/<SYM>_split.parquet；没有记录的代号不写文件。
- 结果汇总写本目录 ref.json（不入库）并传 bucket _meta/ref/ref.json；有它 manifest 就不再排 B13。
  瞬时错误重试仍失败时不写汇总、返回非 0，下一轮重跑整批（请求少，不做续传）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402  （run 把 download/ 加进 sys.path，并带上 manifest、thetadl）

T, M = R.T, R.M
import thetaref  # noqa: E402

START = date(2016, 1, 1)
RATE_HAD = '2024-01-01'                 # bucket 里原有利率文件的起点：新文件早于它才算补到
PROBE_RATE = ('SOFR', date(2016, 1, 1), date(2016, 1, 31))
PROBE_EQ = 'AAPL'
EQUITIES = list(dict.fromkeys(M.ETF + M.STOCK + M.ADDED))
WORK = R.IB2 / 'temp' / 'refdata'
REMOTE = f'{R.REMOTE}/ref'
META = '_meta/ref/ref.json'
RETRIES = 5


class Denied(Exception):
    """服务端回无权限（订阅档不够）。"""


class Refused(Exception):
    """其它非瞬时错误（参数被拒、接口不认这个代号等）：记下原文，不重试。"""


def get(call):
    """一次请求：无数据 → None；无权限 → Denied；瞬时错误按 thetadl 的分类退避重试，仍失败照抛。"""
    for attempt in range(RETRIES):
        try:
            df = call()
            return None if df is None or df.is_empty() else df
        except Exception as e:  # noqa: BLE001
            kind = T._kind(e)
            if kind == 'nodata':
                return None
            msg = f'{type(e).__name__}: {str(e)[:200]}'
            if kind == 'denied':
                raise Denied(msg) from e
            if kind in ('transient', 'session', 'dropped'):
                if attempt < RETRIES - 1:
                    T.time.sleep(5 * 2 ** attempt)
                    continue
                raise
            raise Refused(msg) from e


def _first(df, col):
    return str(df[col].cast(str).min()) if df is not None and col in df.columns else None


def rates(c, end: date, out: Path, log) -> dict:
    sym, a, b = PROBE_RATE
    try:
        probe = get(lambda: c.interest_rate_history_eod(sym, a, b))
    except Denied as e:
        return {'status': 'denied', 'detail': str(e)}
    except Refused as e:
        return {'status': 'refused', 'detail': str(e)}
    if probe is None:
        return {'status': 'nodata', 'detail': f'{sym} {a}→{b} 无数据'}
    got = {}
    for s in thetaref.RATES:
        try:
            df = get(lambda: c.interest_rate_history_eod(s, START, end))
        except (Denied, Refused) as e:
            got[s] = {'status': 'denied' if isinstance(e, Denied) else 'refused', 'detail': str(e)}
            continue
        first = _first(df, 'created')
        if df is None or first is None or first >= RATE_HAD:
            got[s] = {'status': 'nodata', 'first': first}
            continue
        T._atomic_parquet(df, out / 'rate' / f'{s}_rate_eod.parquet')
        got[s] = {'status': 'ok', 'rows': df.height, 'first': first}
        log(f'  利率 {s}：{df.height} 行，{first} 起')
    ok = [s for s, v in got.items() if v['status'] == 'ok']
    return {'status': 'ok' if ok else 'nodata', 'symbols': got}


def actions(c, kind: str, end: date, out: Path, log) -> dict:
    fetch = c.corporate_action_dividend if kind == 'dividend' else c.corporate_action_split
    try:
        get(lambda: fetch(PROBE_EQ, START, end))
    except Denied as e:
        return {'status': 'denied', 'detail': str(e)}
    except Refused as e:
        return {'status': 'refused', 'detail': str(e)}
    rows, with_data, refused = 0, [], {}
    for i, s in enumerate(EQUITIES, 1):
        if i % 10 == 0:
            log(f'  {kind}：{i}/{len(EQUITIES)}')
        try:
            df = get(lambda: fetch(s, START, end))
        except Denied as e:
            return {'status': 'denied', 'detail': f'{s}：{e}'}
        except Refused as e:
            refused[s] = str(e)
            continue
        if df is None:
            continue
        T._atomic_parquet(df, out / kind / f'{s}_{kind}.parquet')
        rows += df.height
        with_data.append(s)
    log(f'  {kind}：{len(with_data)}/{len(EQUITIES)} 只有记录，共 {rows} 行')
    return {'status': 'ok' if with_data else 'nodata', 'symbols': len(with_data), 'rows': rows, 'refused': refused,
            'columns': None if not with_data else list(T.pl.read_parquet(out / kind / f'{with_data[0]}_{kind}.parquet').columns)}


def summary_line(res: dict) -> str:
    def one(name, v):
        st = v.get('status')
        if st == 'denied':
            return f'{name}没有权限（订阅不够）'
        if st == 'nodata':
            return f'{name}服务端无数据'
        if st == 'refused':
            return f'{name}请求被拒：{v["detail"][:80]}'
        if name == '利率':
            ok = {s: x for s, x in v['symbols'].items() if x['status'] == 'ok'}
            return f'利率 {len(ok)}/{len(v["symbols"])} 个代号补到 {min(x["first"] for x in ok.values())} 起'
        return f'{name} {v["symbols"]} 只有记录、{v["rows"]} 行'
    return '；'.join([one('利率', res['rates']), one('分红', res['dividend']), one('拆股', res['split'])])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--plan', action='store_true', help='只列要下的代号，不联网 ThetaData')
    a = ap.parse_args(argv)
    log = lambda s: print(s, flush=True)
    log(f'B13 参考数据：利率 {len(thetaref.RATES)} 个代号，分红 / 拆股 {len(EQUITIES)} 只，{START} 起')
    if a.plan:
        return 0
    shutil.rmtree(WORK, ignore_errors=True)
    out = WORK / 'ref'
    end = T.last_complete_day()
    with T.SingleSession(R.ROOT):
        c = T.make_client('standard')
        res = {'rates': rates(c, end, out, log),
               'dividend': actions(c, 'dividend', end, out, log),
               'split': actions(c, 'split', end, out, log)}
    res.update(start=START.isoformat(), end=end.isoformat(), at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
    if out.exists():
        R.hf(['uvx', 'hf', 'buckets', 'sync', str(out), f'hf://buckets/{R.BUCKET}/{REMOTE}'])
    M.REF_FILE.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding='utf-8')
    R.hf(['uvx', 'hf', 'buckets', 'cp', str(M.REF_FILE), f'hf://buckets/{R.BUCKET}/{META}'])
    log(f'B13 结果：{summary_line(res)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
