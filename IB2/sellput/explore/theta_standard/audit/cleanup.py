"""核对后删除残留（用户 12-18 同意：「核对完之后就执行删除」）。只删逐月逐值核对通过的文件，没通过的一个不删、列出来。

1. 被同目录年区间文件盖住的 EOD / OI 旧月文件：把年文件和月文件都拉下来，取年文件里 date 落在该月的行，
   与月文件按全部列排序后逐值比较（行数、合约数、日期集合都随之一致）；.nodata 月要年文件该月 0 行；
   0 字节的月文件本身没有数据，删它不丢东西（另记年文件该月有几行）。
2. _parts 日分片：对应的 extra/ 月文件里该日的行与分片逐值相同（.nodata 日要该日 0 行）。
删完用 paths_info 再查一遍，确认都没了。
"""
from __future__ import annotations

import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inventory as inv  # noqa: E402

R = inv.R
hive = inv.hive
import polars as pl  # noqa: E402

WORK = R.IB2 / 'temp' / 'cleanup'


def _read(p: Path) -> pl.DataFrame | None:
    return None if p.stat().st_size == 0 else pl.read_parquet(p)


def _same(a: pl.DataFrame, b: pl.DataFrame) -> bool:
    if a.height != b.height or a.schema != b.schema:
        return False
    cols = a.columns
    return a.sort(cols, nulls_last=True).equals(b.sort(cols, nulls_last=True), null_equal=True)


def _ymd(df: pl.DataFrame) -> pl.Expr:
    """date 列化成 YYYYMMDD 整数。有的是日期类型，有的是 YYYYMMDD 整数（option_eod/oi 的 i32），也可能是字符串。"""
    t, d = df.schema['date'], pl.col('date')
    if t.is_integer():
        if df.height == 0 or df['date'].min() > 10_000_000:
            return d.cast(pl.Int64)
        d = d.cast(pl.Date)
    elif t == pl.String:
        return d.str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64)
    return d.dt.strftime('%Y%m%d').cast(pl.Int64)


def _month(df: pl.DataFrame, ym: int) -> pl.DataFrame:
    return df.filter(_ymd(df) // 100 == ym)


def check_months(rows) -> tuple[list[str], list[str], list[str]]:
    """返回 (核对通过的 bucket 路径, 不通过的说明行, 说明行)。"""
    files = {p[len(R.REMOTE) + 1:]: s for p, s, _ in rows if p.startswith(R.REMOTE + '/')}
    sup = inv.superseded(files)
    by_cover = defaultdict(list)
    for k in sup:
        by_cover[inv.COVER[k]].append(k)
    ok, bad, note = [], [], []
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    want = sorted({*by_cover, *sup})
    got = set()
    for i in range(0, len(want), 500):          # 一次拉 500 个，免得每组单独取令牌、撞限流
        chunk = want[i:i + 500]
        try:
            R.fetch([(f'{R.REMOTE}/{k}', str(WORK / k)) for k in chunk])
            got.update(k for k in chunk if (WORK / k).exists())
        except Exception as e:  # noqa: BLE001
            print(f'CLEANUP 拉取第 {i // 500 + 1} 批失败：{type(e).__name__}: {str(e)[:160]}', flush=True)
        print(f'核对：已拉 {min(i + 500, len(want))}/{len(want)} 个文件', flush=True)
    n = 0
    for cover, ks in sorted(by_cover.items()):
        n += 1
        if cover not in got or any(k not in got for k in ks):
            bad += [f'{k}：拉不下来' for k in ks]
            continue
        cp = WORK / cover
        try:
            big = None if cover.endswith('.nodata') else _read(cp)
        except Exception as e:  # noqa: BLE001
            bad += [f'{k}：年文件 {cover} 读不出（{str(e)[:120]}）' for k in ks]
            continue
        for k in ks:
            name = k.rsplit('/', 1)[1]
            sp = hive.span(name)
            mp = WORK / k
            months = [m for m in range(sp[1], sp[2] + 1) if 1 <= m % 100 <= 12]
            sub = None if big is None else pl.concat([_month(big, m) for m in months]) if months else big.clear()
            try:
                if name.endswith('.nodata'):
                    if sub is None or sub.height == 0:
                        ok.append(k)
                    else:
                        bad.append(f'{k}：月份标为无数据，年文件该月却有 {sub.height} 行')
                    continue
                if mp.stat().st_size == 0:
                    ok.append(k)
                    note.append(f'{k}：0 字节空文件；年文件该月 {0 if sub is None else sub.height} 行')
                    continue
                m = _read(mp)
                if sub is None:
                    bad.append(f'{k}：年文件是 .nodata，月文件却有 {m.height} 行')
                elif _same(m, sub):
                    ok.append(k)
                else:
                    bad.append(f'{k}：与年文件该月不一致（月 {m.height} 行，年文件该月 {sub.height} 行）')
            except Exception as e:  # noqa: BLE001
                bad.append(f'{k}：核对出错 {type(e).__name__}: {str(e)[:120]}')
        if n % 50 == 0:
            print(f'核对年文件 {n}/{len(by_cover)}：通过 {len(ok)}，不通过 {len(bad)}', flush=True)
    shutil.rmtree(WORK, ignore_errors=True)
    return [f'{R.REMOTE}/{k}' for k in ok], bad, note


SUBSET: list[str] = []


def _missing(part: pl.DataFrame, whole: pl.DataFrame) -> int:
    """part 里有多少行在 whole 里找不到（按整行比，计重复次数）。列名要一样，类型按 whole 的转。"""
    if set(part.columns) != set(whole.columns):
        return part.height or 1
    part = part.select(whole.columns).cast(dict(whole.schema))
    have = whole.select(pl.struct(pl.all()).hash().alias('h'))['h'].value_counts()
    need = part.select(pl.struct(pl.all()).hash().alias('h'))['h'].value_counts()
    j = need.join(have, on='h', how='left', suffix='_w').fill_null(0)
    return int((j['count'] - j['count_w']).clip(lower_bound=0).sum())


def check_parts(rows) -> tuple[list[str], list[str]]:
    parts = [p for p, _, _ in rows if p.startswith('_parts/')]
    by_month = defaultdict(list)
    for p in parts:
        head, _, tail = p.partition('.parts/')
        by_month[head[len('_parts/'):] + '.parquet'].append(p)
    ok, bad = [], []
    for rel, ps in by_month.items():
        shutil.rmtree(WORK, ignore_errors=True)
        WORK.mkdir(parents=True)
        # 旧规格（如 dte10）没下完的月份，后来按不限到期日（dteNone）整月重下了：那个月文件是它的超集，按子集核对
        wide = re.sub(r'_dte\d+_(\d{6})\.parquet$', r'_dteNone_\1.parquet', rel)
        try:
            R.fetch([(f'{R.REMOTE}/{rel}', str(WORK / 'month.parquet')), (f'{R.REMOTE}/{wide}', str(WORK / 'wide.parquet'))] +
                    [(p, str(WORK / f'p{i}_{p.rsplit("/", 1)[1]}')) for i, p in enumerate(ps)])
            subset = not (WORK / 'month.parquet').exists() and wide != rel and (WORK / 'wide.parquet').exists()
            month = pl.read_parquet(WORK / ('wide.parquet' if subset else 'month.parquet'))
        except Exception as e:  # noqa: BLE001
            bad += [f'{p}：对应月文件 {rel}（或 {wide}）拉不下来或读不出（{str(e)[:120]}）' for p in ps]
            continue
        for i, p in enumerate(ps):
            name = p.rsplit('/', 1)[1]
            sub = month.filter(_ymd(month) == int(name[:8]))
            if name.endswith('.nodata'):
                (ok if subset or sub.height == 0 else bad).append(
                    p if subset or sub.height == 0 else f'{p}：标为无数据，月文件该日有 {sub.height} 行')
                continue
            d = pl.read_parquet(WORK / f'p{i}_{name}')
            if subset:
                try:
                    miss = _missing(d, sub)
                except Exception as e:  # noqa: BLE001
                    bad.append(f'{p}：和 {wide} 比不了（{str(e)[:120]}）')
                    continue
                if miss == 0:
                    ok.append(p)
                    SUBSET.append(f'{p}：{d.height} 行全部在 {wide} 该日的 {sub.height} 行里')
                else:
                    bad.append(f'{p}：{miss} 行不在 {wide} 该日里（分片 {d.height} 行，月文件 {sub.height} 行）')
            elif _same(d, sub):
                ok.append(p)
            else:
                bad.append(f'{p}：与月文件该日不一致（分片 {d.height} 行，月文件 {sub.height} 行）')
    shutil.rmtree(WORK, ignore_errors=True)
    return ok, bad


def uploads() -> None:
    """被盖住的月文件和盖住它的年文件，服务器上传时间按小时数一下：月文件晚于年文件上传，说明删过之后又被传了回来。"""
    up = inv.UPLOADED
    hours = defaultdict(lambda: [0, 0])
    later = []
    for k, cover in inv.COVER.items():
        a, b = up.get(f'{R.REMOTE}/{k}'), up.get(f'{R.REMOTE}/{cover}')
        if a:
            hours[a[:13]][0] += 1
        if a and b and a > b:
            later.append((k, a, b))
    for p in {f'{R.REMOTE}/{c}' for c in inv.COVER.values()}:
        if up.get(p):
            hours[up[p][:13]][1] += 1
    for h, (n_month, n_year) in sorted(hours.items()):
        print(f'CLEANUP 上传时间 {h}时 月文件 {n_month} 年文件 {n_year}', flush=True)
    print(f'CLEANUP 月文件上传晚于盖住它的年文件 {len(later)} 个', flush=True)
    for k, a, b in later[:15]:
        print(f'CLEANUP 晚传 {k} 月 {a} 年 {b}', flush=True)


def run() -> None:
    rows = inv.listing()
    months_ok, months_bad, notes = check_months(rows)
    parts_ok, parts_bad = check_parts(rows)
    go = months_ok + parts_ok
    print(f'CLEANUP 核对：月文件通过 {len(months_ok)}，不通过 {len(months_bad)}；日分片通过 {len(parts_ok)}，不通过 {len(parts_bad)}', flush=True)
    for line in months_bad + parts_bad:
        print(f'CLEANUP 不通过 {line}', flush=True)
    for line in notes + SUBSET:
        print(f'CLEANUP 备注 {line}', flush=True)
    uploads()
    if go:
        for i in range(0, len(go), 1000):
            R.api().batch_bucket_files(R.BUCKET, delete=go[i:i + 1000])
        left = R.paths_info(go)
        print(f'CLEANUP 删除 {len(go)} 个；删后再查仍在 {len(left)} 个', flush=True)
        for p in sorted(left)[:20]:
            print(f'CLEANUP 仍在 {p}', flush=True)


if __name__ == '__main__':      # 单独进程跑：hf_xet 下载会起线程，和重压的多进程 fork 混在一个进程里会卡死
    try:
        run()
    except Exception as e:  # noqa: BLE001
        print(f'CLEANUP 出错：{type(e).__name__}: {str(e)[:300]}', flush=True)
