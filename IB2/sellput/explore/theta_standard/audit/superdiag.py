"""只读：看几个没通过核对的旧规格文件，缺的那些行是什么（宽文件里同一合约·日有没有、哪几列不同、按到期天数和日期怎么分布）。前缀 SDIAG。"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import supersede as S  # noqa: E402

R, pl = S.R, S.pl
X = 'extra/'
CASES = [
    ('option_eod/underlying=AAPL/year=2024/AAPL_eod_dte120_202401-202412.parquet', 'option_eod/underlying=AAPL/year=2024/AAPL_eod_dte3650_202401-202412.parquet'),
    ('option_eod/underlying=SPY/year=2026/SPY_eod_dte120_202601-202611.parquet', 'option_eod/underlying=SPY/year=2026/SPY_eod_dte3650_202601-202611.parquet'),
    ('option_oi/underlying=MSFT/year=2020/MSFT_oi_dte120_202001-202012.parquet', 'option_oi/underlying=MSFT/year=2020/MSFT_oi_dte3650_202001-202012.parquet'),
    ('option_quote_1m/underlying=BA/year=2024/month=06/BA_quote_1m_0930-1600_dte10_202406.parquet', 'option_quote_1m/underlying=BA/year=2024/month=06/BA_quote_1m_0930-1600_dte45_202406.parquet'),
    ('option_quote_1m/underlying=AMAT/year=2024/month=01/AMAT_quote_1m_0930-1600_dte10_202401.parquet', 'option_quote_1m/underlying=AMAT/year=2024/month=01/AMAT_quote_1m_0930-1600_dte45_202401.parquet'),
]


def say(s):
    print(f'SDIAG {s}', flush=True)


def main():
    api = R.api()
    d = S.WORK / 'diag'
    d.mkdir(parents=True, exist_ok=True)
    for old, wide in CASES:
        try:
            api.download_bucket_files(R.BUCKET, [(X + old, str(d / 'o.parquet')), (X + wide, str(d / 'w.parquet'))])
            o, w = pl.read_parquet(d / 'o.parquet'), pl.read_parquet(d / 'w.parquet')
            say(f'== {old.rsplit("/", 1)[1]}：旧 {o.height} 行 {o.columns}；宽 {w.height} 行；列一样 {o.columns == w.columns}')
            o = o.select(w.columns).cast(dict(w.schema))
            keys = [c for c in ('date', 'ms_of_day', 'expiration', 'strike', 'right') if c in w.columns]
            miss = o.join(w, on=o.columns, how='anti', nulls_equal=True)
            say(f'缺 {miss.height} 行；键 {keys}')
            if miss.height == 0:
                continue
            hit = miss.join(w, on=keys, how='inner', suffix='_w')
            say(f'缺的行里，宽文件有同一键的 {hit.select(keys).unique().height} 个键（共 {miss.select(keys).unique().height} 个键）')
            diff = [c for c in w.columns if c not in keys and f'{c}_w' in hit.columns
                    and hit.filter(pl.col(c).ne_missing(pl.col(f'{c}_w'))).height]
            say(f'同键时值不同的列：{diff}')
            for c in diff[:4]:
                say(f'  {c} 例：' + str(hit.filter(pl.col(c).ne_missing(pl.col(f"{c}_w"))).select(keys + [c, f"{c}_w"]).head(3).rows()))
            nokey = miss.join(w, on=keys, how='anti')
            if nokey.height:
                say(f'宽文件完全没有的键 {nokey.height} 行，例：{nokey.select(keys).head(5).rows()}')
                if 'date' in keys and 'expiration' in keys:
                    say('  按日期：' + str(nokey.group_by('date').len().sort('len', descending=True).head(6).rows()))
                    say('  按到期日：' + str(nokey.group_by('expiration').len().sort('len', descending=True).head(6).rows()))
            dup_o = o.height - o.unique().height
            dup_w = w.height - w.unique().height
            say(f'整行重复：旧 {dup_o}，宽 {dup_w}；同键多行：旧 {o.height - o.select(keys).unique().height}，宽 {w.height - w.select(keys).unique().height}')
        except Exception as e:  # noqa: BLE001
            say(f'出错 {old}：{type(e).__name__}: {str(e)[:200]}')


if __name__ == '__main__':
    main()
