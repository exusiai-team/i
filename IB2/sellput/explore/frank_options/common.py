"""frank_options 公用：从 bucket 只读下载、按规格挑文件、用平价关系求标的价。"""
import re
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path

import polars as pl
from huggingface_hub import HfApi
from huggingface_hub.utils import build_hf_headers, get_session

BUCKET = 'silverwolf-x/i'
KEY = ['date', 'expiration', 'strike', 'right']


def hm(h, m=0):
    return (h * 60 + m) * 60_000


def listing(ds, sym, year=None):
    p = f'extra/{ds}/underlying={sym}' + (f'/year={year}' if year else '')
    return sorted((x.path, x.size) for x in HfApi().list_bucket_tree(BUCKET, prefix=p, recursive=True)
                  if getattr(x, 'size', None) is not None and x.path.endswith('.parquet'))


def fetch(path, folder):
    out = Path(folder) / path.replace('/', '__')
    for k in range(6):
        try:
            with get_session().stream('GET', f'https://huggingface.co/buckets/{BUCKET}/resolve/{path}', headers=build_hf_headers(),
                                      follow_redirects=True, timeout=180) as r:
                r.raise_for_status()
                with open(out, 'wb') as f:
                    for b in r.iter_bytes(1 << 20):
                        f.write(b)
            return out
        except Exception as e:  # noqa: BLE001
            print('retry', k, path.split('/')[-1], type(e).__name__, flush=True)
            time.sleep(5 * (k + 1))
    raise RuntimeError(f'取不到 {path}')


def widest(files):
    """同一分区可能有两种规格（dte120 与 dte3650 等）：只留到期上限最大的一档；没写 dte 的当作不限。"""
    def dte(p):
        m = re.search(r'_dte(\d+)_', p)
        return int(m.group(1)) if m else 99999
    by = {}
    for p, s in files:
        by.setdefault(str(Path(p).parent), []).append((dte(p), p, s))
    out = []
    for v in by.values():
        top = max(d for d, _, _ in v)
        out += [(p, s) for d, p, s in v if d == top]
    return sorted(out)


def d2i(c):
    """yyyymmdd 整数列 → 日期。"""
    return pl.col(c).cast(pl.String).str.to_date('%Y%m%d')


def date_of(i):
    i = int(i)
    return date(i // 10000, i // 100 % 100, i % 100)


def spots(q):
    """每个（日，时刻，到期日）用平价求远期：取 |C-P| 最小的 5 个行权价的中位数。q 需含 date ms_of_day expiration strike right bid ask。"""
    q = q.filter((pl.col('bid') > 0) & (pl.col('ask') >= pl.col('bid'))).with_columns(mid=(pl.col('bid') + pl.col('ask')) / 2)
    k = ['date', 'ms_of_day', 'expiration', 'strike']
    c = q.filter(pl.col('right') == 'C').select(*k, c='mid')
    p = q.filter(pl.col('right') == 'P').select(*k, p='mid')
    j = c.join(p, on=k).with_columns(f=pl.col('strike') + pl.col('c') - pl.col('p'), g=(pl.col('c') - pl.col('p')).abs())
    return (j.sort('g').group_by(k[:3], maintain_order=True).head(5).group_by(k[:3])
            .agg(fwd=pl.col('f').median(), n=pl.len()).sort(k[:3]))


def tmp():
    return tempfile.mkdtemp(prefix='fo_')


def rm(d):
    shutil.rmtree(d, ignore_errors=True)
