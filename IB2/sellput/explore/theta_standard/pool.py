"""B11 扩池的名单（issue #10，2026-12-13 用户定）：全部期权代码按 dte ≤ MAX_DTE 的期权成交额排名，每年取前 TOP，
各年并集去掉已有的 79 只（manifest.ALL79）。cloud.py 走到占位批 B11-0 时起本脚本做子进程（占 ThetaData 会话）。
python -B IB2/sellput/explore/theta_standard/pool.py [--plan]      --plan 只列抽样日与已有进度，不联网 ThetaData

- 抽样日：每年 6 月第二个周三（6 月 8–14 日之间没有美股休市日；2016–2026 都在 Standard 的历史范围内）。
- 成交额：当天 EOD 全链（expiration='*'、max_dte=MAX_DTE）的 Σ volume × close × 100。一天对每个代码一个请求，约 6000 个。
- 断点续跑：每做完一个抽样日，把该日各代码的成交额写 bucket _meta/pool/day_YYYYMMDD.json；开跑先拉回，已有的日子不重做。
- 名单写本目录 pool.json（不入库）并传 bucket _meta/pool/pool.json；manifest.b11 按它展开 B11 的 EOD / OI 批。
代码改名、退市不特殊处理：按当时的代码请求，代码有效区间外的月份服务端回无数据，记 .nodata。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402  （run 把 download/ 加进 sys.path，并带上 manifest、thetadl）

T, M = R.T, R.M
TOP = 1000      # 2026-12-19 用户要再扩大：300 → 1000，并加每年 12 月的抽样日（v2）
VERSION = 2
MAX_DTE = 45
YEARS = range(2016, 2027)
REMOTE = '_meta/pool'
WORK = R.IB2 / 'temp' / 'pool'
FAIL_SHARE = 0.02       # 一个抽样日里请求失败（重试后仍错，不含无数据）的代码超过这个比例，这天不算做完
RETRIES, PAUSE = 4, 3.0
ROOT_RE = re.compile(r'[A-Z][A-Z0-9]{0,9}')


def sample_day(y: int, month: int = 6) -> date:
    """y 年 month 月第二个周三（6 月、12 月的 8–14 日都没有美股休市日）。"""
    first = date(y, month, 1)
    return first + timedelta(days=(2 - first.weekday()) % 7 + 7)


def sample_days(last: date | None = None) -> list[date]:
    """v2 抽样日：每年 6 月、12 月第二个周三，到最近一个完整交易日为止。只抽 6 月会漏掉 6 月以后才上市、期权很活跃的新股
    （2026 年 SpaceX 06-12、Anthropic 11-19 上市，6 月抽样日 06-10 两只都还没有）。"""
    last = last or T.last_complete_day()
    return [d for y in YEARS for d in (sample_day(y, 6), sample_day(y, 12)) if d <= last]


def roots(raw: list[str]) -> list[str]:
    """服务端代码列表 → 去重排序，只留普通代码（字母开头、字母数字，最长 10 位）。"""
    return sorted({s.strip().upper() for s in raw if s and ROOT_RE.fullmatch(s.strip().upper())})


def premium(df, d: date) -> float:
    """一天 EOD 全链响应 → dte ≤ MAX_DTE 合约的成交额（美元）。没有成交的合约 close 为 0，不影响和。"""
    import polars as pl
    if df is None or df.is_empty():
        return 0.0
    exp = pl.col('expiration').cast(pl.String).str.to_date('%Y%m%d')
    v = df.filter((exp - pl.lit(d)).dt.total_days().is_between(0, MAX_DTE)).select(
        (pl.col('volume').cast(pl.Float64) * pl.col('close').cast(pl.Float64)).sum() * 100).item()
    return float(v or 0.0)


def rank_day(client, d: date, syms: list[str], workers: int, log=print) -> tuple[dict[str, float], list[str]]:
    """抽样日 d 每个代码的成交额（只留 > 0 的）与重试后仍失败的代码。"""
    def one(sym):
        for attempt in range(RETRIES + 1):
            try:
                df, error = T._attempt(lambda: client.option_history_eod(symbol=sym, expiration='*', start_date=d,
                                                                         end_date=d, max_dte=MAX_DTE))
                if error is not None:          # 太大 / 服务端数据损坏：dte45 单日不该出现，记失败
                    raise error
                return sym, premium(df, d), None
            except Exception as e:  # noqa: BLE001
                if attempt == RETRIES or T._kind(e) == 'denied':
                    return sym, 0.0, str(e).replace('\n', ' ')[:200]
                time.sleep(PAUSE * (attempt + 1))
    out, failed, t0 = {}, [], time.time()
    with ThreadPoolExecutor(workers) as ex:
        for i, (sym, value, err) in enumerate(ex.map(one, syms), 1):
            if err:
                failed.append(sym)
            elif value > 0:
                out[sym] = value
            if i % 250 == 0 or i == len(syms):
                el = time.time() - t0
                log(f'{d} 代码 {i}/{len(syms)}：有成交 {len(out)}，失败 {len(failed)}，已用 {el / 60:.0f} 分钟，'
                    f'这天还要约 {el / i * (len(syms) - i) / 60:.0f} 分钟')
    return out, failed


def build(days: dict[str, dict[str, float]], top: int = TOP, have=None) -> dict:
    """各抽样日取成交额前 top，并集去掉 have（默认 manifest.ALL79）；名单按各年最好名次、再按代码排序。"""
    have = set([*M.ALL79, *M.IPO26] if have is None else have)     # IPO26 由 B16 按 79 只的规格单独下
    best: dict[str, int] = {}
    per_year = {}
    for d, values in sorted(days.items()):
        ranked = sorted(values, key=lambda s: (-values[s], s))[:top]
        per_year[d] = ranked
        for i, s in enumerate(ranked):
            best[s] = min(best.get(s, i), i)
    pool = sorted((s for s in best if s not in have), key=lambda s: (best[s], s))
    return {'built': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'version': VERSION, 'top': top,
            'max_dte': MAX_DTE, 'days': sorted(days), 'per_year': per_year, 'pool': pool}


def _pull() -> dict[str, dict[str, float]]:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'sync', f'hf://buckets/{R.BUCKET}/{REMOTE}', str(WORK)])
    except RuntimeError as e:
        print(f'WARN 拉回已做的抽样日失败（从头做）：{str(e)[-200:]}', flush=True)
    out = {}
    for f in sorted(WORK.glob('day_*.json')):
        data = json.loads(f.read_text(encoding='utf-8'))
        out[data['date']] = data['premium']
    return out


def _push(path: Path):
    R.hf(['uvx', 'hf', 'buckets', 'cp', str(path), f'hf://buckets/{R.BUCKET}/{REMOTE}/{path.name}'])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--plan', action='store_true', help='只列抽样日与已有进度，不联网 ThetaData')
    a = ap.parse_args(argv)
    days = _pull()
    want = sample_days()
    todo = [d for d in want if d.isoformat() not in days]
    print(f'B11 名单：抽样日 {len(want)} 个，已做 {len(days)}，待做 {[d.isoformat() for d in todo]}', flush=True)
    if a.plan:
        return 0
    if todo:
        with T.SingleSession(R.ROOT):
            client = T.make_client('standard')
            syms = roots([str(x) for x in client.option_list_symbols().to_series(0).to_list()])
            print(f'期权代码 {len(syms)} 个', flush=True)
            for k, d in enumerate(todo, 1):
                values, failed = rank_day(client, d, syms, workers=T.TIERS['standard'][2] * T.OVERSUB,
                                          log=lambda s, k=k: print(f'抽样日 {k}/{len(todo)} {s}', flush=True))
                if len(failed) > FAIL_SHARE * len(syms):
                    print(f'FAIL {d} 失败 {len(failed)} 个代码（超过 {FAIL_SHARE:.0%}），这天不记，下次重做：'
                          f'{failed[:20]}', flush=True)
                    return 1
                f = WORK / f'day_{d:%Y%m%d}.json'
                f.write_text(json.dumps({'date': d.isoformat(), 'premium': values, 'failed': failed}, sort_keys=True),
                             encoding='utf-8')
                _push(f)
                days[d.isoformat()] = values
    result = build({d: v for d, v in days.items() if d in {x.isoformat() for x in want}})
    prev = WORK / 'pool.json'           # 上一版名单（_pull 一并拉回）：记下 v1 的代码，12 月补那边新加的另起规格从 12-01 补
    if prev.is_file():
        old = json.loads(prev.read_text(encoding='utf-8'))
        result['v1'] = old.get('v1') or (old['pool'] if old.get('version', 1) < VERSION else None)
    if result.get('v1') is None:
        result.pop('v1', None)
    M.POOL_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp = WORK / 'pool.json'
    shutil.copyfile(M.POOL_FILE, tmp)
    _push(tmp)
    print(f'B11 名单：{len(result["pool"])} 只（{len(want)} 个抽样日各取前 {TOP} 的并集，去掉 79 只和 B16 两只；'
          f'v1 {len(result.get("v1") or [])} 只）：{" ".join(result["pool"][:30])} …', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
