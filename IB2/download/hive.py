"""IB2 全部本地数据的唯一布局与读写入口（data/extra，HF bucket silverwolf-x/i 的 extra/ 镜像）。

  <数据集>/underlying=<SYM>/[year=YYYY/[month=MM/]]<原文件名>      分区深度按数据集固定（LAYOUT）
    month  option_eod option_oi option_quote_<iv> option_at stock_eod index_eod ohlc_1m
    year   option_events（财报事件期权 EOD，年取 entry）
    sym    yf_daily yf_adj yf_raw yf_1h yf_5m yf_1m ib_<bar>（一个标的一两个文件）
    flat   yf_earnings ref/（日历、到期日、利率，平铺）
每个（数据集，标的）只放一个超集规格（dte 最大、时间窗最宽、call+put），更小的 dte 在内存里过滤，不另存子集；
.nodata（该块确认无数据）、.gaps.json（服务端损坏而跳过的记录）与数据同在分区目录。

写：path(数据集, 标的, 文件名, 年, 月) 给路径（唯一拼路径处），write(df, …) 原子写 zstd 19。
读：scan(数据集, 标的, a, b) → LazyFrame：先按目录名剪出与 [a, b] 相交的分区（单日只列 1 个目录），
    再 scan_parquet(文件列表, hive_partitioning=True)，underlying / year / month 成列；不给标的则整数据集 glob（核对、探索用，
    每次要列全部文件，约 0.2 s）。files / dirs 是同一剪枝的文件 / 目录列表，给要按文件名挑文件、算指纹的调用方（thetadl、market）。

python download/hive.py audit     # 列出混入两种规格的分区（应为空）
"""
import argparse
import os
import re
import sys
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import EXTRA

PARQUET = dict(compression='zstd', compression_level=19)
LAYOUT = {'option_eod': 'month', 'option_oi': 'month', 'option_at': 'month', 'stock_eod': 'month', 'index_eod': 'month',
          'ohlc_1m': 'month', 'option_events': 'year',
          'yf_daily': 'sym', 'yf_adj': 'sym', 'yf_raw': 'sym', 'yf_1h': 'sym', 'yf_5m': 'sym', 'yf_1m': 'sym',
          'yf_earnings': 'flat'}
_KEYS = {'month': {'underlying': pl.String, 'year': pl.Int16, 'month': pl.Int8},
         'year': {'underlying': pl.String, 'year': pl.Int16}, 'sym': {'underlying': pl.String}, 'flat': {}}
HIVE_SCHEMA = _KEYS['month']
_ENDPOINT = {'option-eod': 'option_eod', 'put-eod': 'option_eod', 'option-oi': 'option_oi', 'option-at-time': 'option_at',
             'stock-eod': 'stock_eod', 'index-eod': 'index_eod', 'events': 'option_events'}


def depth(dataset: str) -> str:
    """数据集的分区深度：LAYOUT，另有 option_quote_<iv>（按月）、ib_<bar>（按标的）两族。"""
    if dataset in LAYOUT:
        return LAYOUT[dataset]
    if dataset.startswith('option_quote_'):
        return 'month'
    if dataset.startswith('ib_'):
        return 'sym'
    raise KeyError(f'未登记的数据集：{dataset}（加进 hive.LAYOUT）')


def dataset_of(endpoint: str, params: dict | None = None) -> str:
    """thetadl 端点 → 数据集。1 分钟报价是 option_quote_1m，其它间隔各一个 option_quote_<iv>。"""
    if endpoint == 'option-quote':
        return f"option_quote_{(params or {}).get('interval', '1m')}"
    return _ENDPOINT[endpoint]


def path(dataset: str, sym: str | None, name: str, y: int | None = None, m: int | None = None, root: Path = EXTRA) -> Path:
    """唯一的拼路径处：按数据集的分区深度放进 underlying= / year= / month= 目录。"""
    d, p = depth(dataset), root / dataset
    if d != 'flat':
        p = p / f'underlying={sym}'
    if d in ('year', 'month'):
        p = p / f'year={y}'
    if d == 'month':
        p = p / f'month={m:02d}'
    return p / name


def write(df: pl.DataFrame, dataset: str, sym: str | None, name: str, y: int | None = None, m: int | None = None,
          root: Path = EXTRA) -> Path:
    """原子写（临时文件 + os.replace），zstd 19；中途中断不留半个文件。"""
    p = path(dataset, sym, name, y, m, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f'{p.name}.{os.getpid()}.tmp')
    df.write_parquet(tmp, **PARQUET)
    os.replace(tmp, p)
    return p


def dirs(dataset: str, sym: str | None = None, root: Path = EXTRA, a: date | None = None, b: date | None = None) -> list[Path]:
    """某标的在数据集里的叶子分区目录。给 a / b 时按目录名剪枝，只进与 [a, b] 相交的 year= / month= 分区：
    读一天只列 1 个目录，不列全段八十多个（thetadl._sources 每次约 45 → 3 ms，冷回测每单都要调，#114）。"""
    d = depth(dataset)
    if d == 'flat':
        return [root / dataset] if (root / dataset).is_dir() else []
    top = root / dataset / f'underlying={sym}'
    if d == 'sym':
        return [top] if top.is_dir() else []
    lo, hi = a or date.min, b or date.max
    out = []
    try:
        years = sorted(e.name for e in os.scandir(top) if e.is_dir() and e.name.startswith('year='))
    except FileNotFoundError:
        return out
    for yn in years:
        y = int(yn[5:])
        if not lo.year <= y <= hi.year:
            continue
        if d == 'year':
            out.append(top / yn)
            continue
        for e in sorted(os.scandir(top / yn), key=lambda e: e.name):
            if e.is_dir() and e.name.startswith('month=') and (lo.year, lo.month) <= (y, int(e.name[6:])) <= (hi.year, hi.month):
                out.append(top / yn / e.name)
    return out


def files(dataset: str, sym: str | None = None, a: date | None = None, b: date | None = None, root: Path = EXTRA,
          pattern: str = '*.parquet') -> list[Path]:
    """dirs 剪枝后的数据文件（默认 parquet，可换 pattern 只要某个规格）。"""
    return [f for d in dirs(dataset, sym, root, a, b) for f in sorted(d.glob(pattern))]


def scan(dataset: str, sym: str | None = None, a: date | None = None, b: date | None = None, root: Path = EXTRA,
         pattern: str = '*.parquet') -> pl.LazyFrame:
    """读一个数据集；分区键成列。给 sym 时只读剪枝后的文件（没有文件报 FileNotFoundError），不给则整数据集 glob。
    a / b 只剪分区，不过滤行：同一月文件里的行由调用方按自己的时间列过滤。"""
    keys = _KEYS[depth(dataset)]
    if sym is None and depth(dataset) != 'flat':
        src = root / dataset / '**' / pattern
    else:
        src = files(dataset, sym, a, b, root, pattern)
        if not src:
            raise FileNotFoundError(f'{dataset} 没有 {sym} 在 {a}..{b} 的文件（{root}）')
    return pl.scan_parquet(src, hive_partitioning=bool(keys), hive_schema=keys or None)


def read(dataset: str, sym: str | None = None, a: date | None = None, b: date | None = None, root: Path = EXTRA,
         pattern: str = '*.parquet') -> pl.DataFrame:
    """= scan(...).collect()，去掉分区键列：拿回与原文件同样的列（yfdata、ibdata 这类整文件读的调用方用）。"""
    keys = list(_KEYS[depth(dataset)])
    return scan(dataset, sym, a, b, root, pattern).drop(keys).collect()


def audit(root: Path = EXTRA) -> list[tuple[str, list[str]]]:
    """按月分区的数据集里，同一分区混入两种规格（文件名去掉 _YYYYMM 后不同，如 dte50 与 dte120）的分区：[(分区相对路径, 文件名)]。
    scan 读整个分区，混入子集会读到重复行；thetadl 不往 hive 写子集，这里用来复查。"""
    out = []
    for ds in sorted(e.name for e in os.scandir(root) if e.is_dir() and not e.name.startswith(('.', 'ref'))):
        try:
            if depth(ds) != 'month':
                continue
        except KeyError:
            continue
        for dp, _, fs in os.walk(root / ds):
            specs = {re.sub(r'_\d{6}$', '', f.rsplit('.', 1)[0]) for f in fs if f.endswith(('.parquet', '.nodata'))}
            if len(specs) > 1:
                out.append((Path(dp).relative_to(root).as_posix(), sorted(fs)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', choices=['audit'])
    ap.add_argument('--root', type=Path, default=EXTRA)
    args = ap.parse_args(argv)
    bad = audit(args.root)
    for part, fs in bad:
        print(part, fs)
    print(f'混入两种规格的分区：{len(bad)}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
