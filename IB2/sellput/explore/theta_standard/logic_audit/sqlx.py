"""DuckDB 里共用的宏与小工具。"""
import os

import duckdb

MACROS = """
create or replace macro d8(x) as make_date((x // 10000)::int, ((x // 100) % 100)::int, (x % 100)::int);
create or replace macro s2(x) as (x::hugeint * (x + 1) * (2 * x + 1)) // 6;
create or replace macro nz(x) as coalesce(x, 0);
create or replace macro ncdf(x) as case when x is null then null else (case when x >= 0 then 1 - tail(x) else tail(-x) end) end;
create or replace macro tail(x) as 0.3989422804014327 * exp(-least(x, 38) * least(x, 38) / 2) *
  (0.319381530 / (1 + 0.2316419 * x) - 0.356563782 / pow(1 + 0.2316419 * x, 2) + 1.781477937 / pow(1 + 0.2316419 * x, 3)
   - 1.821255978 / pow(1 + 0.2316419 * x, 4) + 1.330274429 / pow(1 + 0.2316419 * x, 5));
"""


def connect(db=':memory:', mem=os.environ.get('SQLMEM', '11GB'), threads=4, tmp='ddtmp'):
    con = duckdb.connect(db)
    con.execute(f"set memory_limit='{mem}'; set threads={threads}; set temp_directory='{tmp}'; set preserve_insertion_order=false")
    # tail 要先于 ncdf 定义
    parts = [p.strip() for p in MACROS.split('create or replace macro') if p.strip()]
    parts.sort(key=lambda p: p.startswith('ncdf'))
    for p in parts:
        con.execute('create or replace temp macro ' + p.rstrip().rstrip(';'))
    return con


def lst(paths):
    return '[' + ','.join("'" + str(p).replace("'", "''") + "'" for p in paths) + ']'
