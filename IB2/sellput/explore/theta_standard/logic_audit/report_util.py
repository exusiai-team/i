"""汇总脚本共用：把 prev/ 下各次运行的结果挂成视图，表格打印到日志（只有计数、位置、幅度）。"""
import os
from pathlib import Path

import duckdb

import scan_a
import scan_b


def db(root='prev'):
    con = duckdb.connect()
    con.execute(f"set memory_limit='{os.environ.get('RMEM', '12GB')}'")
    for t in sorted(set(scan_a.SCHEMA) | set(scan_b.SCHEMA) | {'unit'}):
        fs = [str(p) for p in Path(root).rglob(f'{t}.units_*.parquet')]
        if fs:
            con.execute(f"create or replace view {t} as select * from read_parquet({fs}, union_by_name = true)")
        else:
            c = {**scan_a.SCHEMA, **scan_b.SCHEMA}.get(t)
            if c:
                con.execute(f'create or replace table {t} ({c})')
    return con


def show(con, title, sql, n=200):
    print(f'\n### {title}', flush=True)
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(n)
        print('\t'.join(cols))
        for r in rows:
            print('\t'.join('' if x is None else f'{x:.4g}' if isinstance(x, float) else str(x) for x in r))
        rest = len(cur.fetchall())
        if rest:
            print(f'…另有 {rest} 行')
    except Exception as e:  # noqa: BLE001
        print(f'出错 {type(e).__name__}: {str(e)[:300]}')
