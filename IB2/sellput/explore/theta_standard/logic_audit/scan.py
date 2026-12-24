"""跑一个分片：按 plan/units_<阶段>_<i>.json 逐单元下载、检查、删本地文件，结果存 res/*.parquet。只读 bucket。"""
import argparse
import json
import shutil
import time
import traceback
from pathlib import Path

import ahead
import common as C
import scan_a
import scan_b
import sqlx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--units', required=True)
    ap.add_argument('--out', default='res')
    ap.add_argument('--budget-min', type=float, default=300)
    ap.add_argument('--local', default='', help='测试用：不下载，直接读这个目录')
    args = ap.parse_args()
    t0 = time.time()
    units = json.load(open(args.units))
    tag = Path(args.units).stem
    out = Path(args.out)
    out.mkdir(exist_ok=True)
    dbf = Path(f'{tag}.db')
    dbf.unlink(missing_ok=True)
    con = sqlx.connect(':memory:')
    work = Path(f'{tag}.work.db')
    work.unlink(missing_ok=True)
    con.execute(f"attach '{dbf}' as res; attach '{work}' as w; use w")
    con.execute('use res')
    scan_a.init(con)
    scan_b.init(con)
    con.execute('create table if not exists unit (key varchar, files int, bytes bigint, sec double, dl double, err varchar)')
    con.execute('use w')
    done = []
    dl = Path('dl')
    shutil.rmtree(dl, ignore_errors=True)
    lt = Path(args.units).with_name('listing.tsv')
    pre = None
    if lt.exists() and not args.local:
        C.use_listing(lt)
        pre = ahead.Ahead(units, dl)
    nb = 0
    for i, u in enumerate(units):
        if (time.time() - t0) / 60 > args.budget_min:
            print(f'时间用完，剩 {len(units) - i} 个单元', flush=True)
            break
        t = time.time()
        if not pre:
            shutil.rmtree(dl, ignore_errors=True)
        grab = pre.get if pre else (lambda ps: get(args, ps, dl))
        err = None
        sec_dl = 0.0
        try:
            if u['stage'] == 'a':
                got = grab([p['path'] for p in u['files']])
                sec_dl = time.time() - t
                scan_a.run(con, u, got)
            else:
                sec_dl = scan_b.run(con, u, grab)
            done.append(u['key'])
        except Exception as e:  # noqa: BLE001
            err = f'{type(e).__name__}: {str(e)[:400]}'
            print(f'出错 {u["key"]} {err}', flush=True)
            traceback.print_exc()
            con = reopen(con, dbf, work)
        if pre:
            pre.done(u)
        size = sum(p['size'] for p in u['files'])
        nb += size
        con.execute('insert into res.unit values (?,?,?,?,?,?)', [json.dumps(u['key']), len(u['files']), size, time.time() - t, sec_dl, err])
        for (n,) in con.execute("select table_name from duckdb_tables() where database_name = 'w' and not temporary").fetchall():
            con.execute(f'drop table if exists w.{n}')
        if i % 10 == 0 or time.time() - t > 120:
            print(f'{i + 1}/{len(units)} {u["key"]} {size / 1e6:.0f} MB 用 {time.time() - t:.0f}s（下载 {sec_dl:.0f}s），累计 {nb / 1e9:.1f} GB / {(time.time() - t0) / 60:.0f} 分', flush=True)
    if pre:
        print(f'成批下载 {pre.batches} 次，检查一共等下载 {pre.wait / 60:.1f} 分', flush=True)
    shutil.rmtree(dl, ignore_errors=True)
    for (n,) in con.execute("select table_name from duckdb_tables() where database_name = 'res'").fetchall():
        k = con.execute(f'select count(*) from res.{n}').fetchone()[0]
        if k:
            con.execute(f"copy res.{n} to '{out / f'{n}.{tag}.parquet'}' (format parquet, compression zstd)")
        print(f'{n}: {k} 行', flush=True)
    json.dump(done, open(out / f'{tag}.done.json', 'w'))
    print(f'{tag} 完成 {len(done)}/{len(units)}，{(time.time() - t0) / 60:.1f} 分', flush=True)


def reopen(con, dbf, work):
    """出错后换一个干净连接，结果库接着写。"""
    try:
        con.close()
    except Exception:  # noqa: BLE001
        pass
    work.unlink(missing_ok=True)
    con = sqlx.connect(':memory:')
    con.execute(f"attach '{dbf}' as res; attach '{work}' as w; use w")
    return con


def get(args, paths, dl):
    if args.local:
        return {p: (str(Path(args.local) / p), Path(args.local, p).stat().st_size, 'x') for p in paths if Path(args.local, p).exists()}
    return C.fetch(paths, dl)


if __name__ == '__main__':
    main()
