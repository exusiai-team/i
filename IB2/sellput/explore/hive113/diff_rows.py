"""核对没过的文件：子集里找不到原样的行，在超集里按（合约, 时间）找同一行，列出哪些列不同。"""
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import hive as H
from paths import EXTRA

drop = pl.read_parquet(Path(__file__).with_name('drop.parquet'))
res = pl.read_parquet(Path(__file__).with_name('verify.parquet')).filter(~pl.col('ok'))
pl.Config.set_tbl_rows(-1)
pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_width_chars(250)
for src in res['src']:
    r = drop.filter(pl.col('src') == src).row(0, named=True)
    s = pl.read_parquet(EXTRA / src)
    p = pl.read_parquet([EXTRA / x for x in r['superset']])
    ts = 'created' if 'created' in s.columns else 'timestamp'
    key = ['symbol', 'expiration', 'strike', 'right', ts]
    hp = set(p.select(pl.struct(pl.all()).hash())[:, 0].to_list())
    miss = s.filter(~pl.struct(pl.all()).hash().is_in(list(hp)))
    j = miss.join(p, on=key, how='left', suffix='_p', nulls_equal=True)
    cols = [c for c in s.columns if c not in key]
    diff = {c: int((j[c].ne_missing(j[c + '_p'])).sum()) for c in cols}
    print(src, 'missing', miss.height, 'found by key', int(j[cols[0] + '_p'].is_not_null().sum()),
          'dup keys in S', s.height - s.select(key).unique().height, 'differing cols', {k: v for k, v in diff.items() if v})
    show = [c for c in cols if diff[c]][:4]
    print(j.select(key + [x for c in show for x in (c, c + '_p')]).head(3))
