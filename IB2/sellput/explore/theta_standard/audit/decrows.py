"""只读：打开 bucket partial/2026-12/ 下每个文件，按规格 × 交易日数行（2026-12-23 核对 12 月每天补有没有漏日）。不改 bucket。
每个规格每个交易日：行数、有行的文件数 / 覆盖这天的文件数；.nodata 标记按段计数；某交易日整项 0 行标 EMPTY。
结果逐行打印，前缀 DECROWS。"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run as R  # noqa: E402

T = R.T
WORK = R.IB2 / 'temp' / 'decrows'
DEADLINE = time.time() + 100 * 60
BATCH_BYTES = 3 << 30
HOLIDAYS = {date(2026, 12, 25)}
SEG = re.compile(r'^partial/2026-12/([^/]+)/(\d{4})-(\d{4})/(.+)$')


def say(s: str) -> None:
    print(f'DECROWS {s}', flush=True)


def ymd(df):
    import polars as pl
    t, d = df.schema['date'], pl.col('date')
    if t.is_integer() and (df.height == 0 or df['date'].min() > 10_000_000):
        return d.cast(pl.Int64)
    if t == pl.String:
        return d.str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64)
    return d.cast(pl.Date).dt.strftime('%Y%m%d').cast(pl.Int64)


def per_day(path: Path) -> dict[int, int] | str:
    import polars as pl
    try:
        if 'date' not in pl.read_parquet_schema(path):
            return 'no-date'
        df = pl.read_parquet(path, columns=['date'])
    except Exception as e:  # noqa: BLE001
        return f'unreadable {type(e).__name__}'
    if df.height == 0:
        return {}
    return {k: n for k, n in df.group_by(ymd(df).alias('k')).len().iter_rows()}


def main() -> int:
    api = R.api()
    last = T.ready_day()
    days = [d for d in (date(2026, 12, 1) + timedelta(i) for i in range(31))
            if d <= last and d.weekday() < 5 and d not in HOLIDAYS]
    try:
        tmp = WORK / 'dec.json'
        WORK.mkdir(parents=True, exist_ok=True)
        api.download_bucket_files(R.BUCKET, [('_meta/partial/dec.json', str(tmp))])
        st = json.loads(tmp.read_text(encoding='utf-8'))
        say(f'进度 dec.json：through={st.get("through")} rewound={st.get("rewound")} specs=' +
            ' '.join(f'{k}:{v[5:]}' for k, v in sorted(st.get('specs', {}).items())))
    except Exception as e:  # noqa: BLE001
        say(f'dec.json 读不到：{e}')
    files = []
    for it in api.list_bucket_tree(R.BUCKET, prefix='partial/2026-12', recursive=True):
        if getattr(it, 'type', 'file') == 'file':
            files.append((it.path, int(it.size or 0)))
    say(f'partial/2026-12 共 {len(files)} 个文件 {sum(s for _, s in files) / 1e9:.2f} GB；交易日 {days[0]}..{days[-1]}（{len(days)} 天）')
    by_spec = defaultdict(list)
    for p, s in files:
        m = SEG.match(p)
        if m:
            by_spec[m.group(1)].append((p, s, m.group(2), m.group(3), m.group(4)))
    for spec in sorted(by_spec):
        items = by_spec[spec]
        segs = sorted({(a, b) for _, _, a, b, _ in items})
        nod = defaultdict(int)
        pq = []
        for p, s, a, b, rest in items:
            if p.endswith('.nodata'):
                nod[f'{a}-{b}'] += 1
            elif p.endswith('.parquet'):
                pq.append((p, s, a, b, rest))
        say(f'[{spec}] 段 {" ".join(f"{a}-{b}" for a, b in segs)}；parquet {len(pq)} 个 {sum(s for _, s, *_ in pq) / 1e9:.2f} GB；'
            f'nodata {dict(nod)}；样例 {pq[0][4] if pq else "-"}')
        rows, withrows, cover, bad = defaultdict(int), defaultdict(int), defaultdict(int), []
        batch, size = [], 0

        def flush(batch):
            if not batch:
                return
            d = WORK / 'f'
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
            pairs = [(p, str(d / f'{i}.parquet')) for i, (p, *_rest) in enumerate(batch)]
            api.download_bucket_files(R.BUCKET, pairs)
            for i, (p, s, a, b, rest) in enumerate(batch):
                r = per_day(d / f'{i}.parquet')
                lo, hi = int(f'2026{a}'), int(f'2026{b}')
                for day in days:
                    k = int(f'{day:%Y%m%d}')
                    if lo <= k <= hi:
                        cover[k] += 1
                if isinstance(r, str):
                    bad.append(f'{rest}:{r}')
                    continue
                for k, n in r.items():
                    rows[k] += n
                    withrows[k] += 1
            shutil.rmtree(d, ignore_errors=True)

        for it in pq:
            if time.time() > DEADLINE:
                say(f'[{spec}] 时间到，没读完')
                break
            batch.append(it)
            size += it[1]
            if size >= BATCH_BYTES or len(batch) >= 400:
                flush(batch)
                batch, size = [], 0
        flush(batch)
        empty = []
        for day in days:
            k = int(f'{day:%Y%m%d}')
            if not rows.get(k):
                empty.append(f'{day:%m-%d}')
        say(f'[{spec}] 每天：' + ' '.join(f'{d:%m%d}={rows.get(int(f"{d:%Y%m%d}"), 0)}({withrows.get(int(f"{d:%Y%m%d}"), 0)}/{cover.get(int(f"{d:%Y%m%d}"), 0)})'
                                       for d in days))
        say(f'[{spec}] ' + (f'EMPTY 交易日整项 0 行：{" ".join(empty)}' if empty else '每个交易日都有行') +
            (f'；读不了 {len(bad)} 个：{bad[:5]}' if bad else ''))
        if time.time() > DEADLINE:
            break
    say('完')
    return 0


if __name__ == '__main__':
    sys.exit(main())
