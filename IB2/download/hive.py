"""data/extra（HF bucket silverwolf-x/i 的 extra/ 镜像）的 hive 布局：读（scan / dirs）、写路径（dataset_of / month_dir）、复查（audit）。

  option_eod/ option_oi/ option_quote_1m/ ohlc_1m/   <数据集>/underlying=<SYM>/year=YYYY/month=MM/<原文件名>
  _staging/<SYM>/                                    thetadl 未完成的块（区间文件、_partial、水位、分片）：不发布，scan 读不到
每个（数据集，标的）只放一个超集规格（dte 最大、时间窗最宽、call+put），更小的 dte 在内存里过滤，不另存子集。
.nodata（该月确认无数据）、.gaps.json（服务端损坏而跳过的记录）与数据同在分区目录。
thetadl 下载整月直接写进分区（#113 第十节），ohlc_1m 由 futudata.py 直接写。旧的扁平布局与迁移工具见 #113、git c988b2f。

读：hive.scan('option_quote_1m').filter(pl.col('underlying') == 'SPY')。分区里有 .nodata / .gaps.json，
polars 2.0 的 scan_parquet(目录) 会因扩展名不一报错，必须用 **/*.parquet glob（scan 已封装）。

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

DATASETS = ('option_eod', 'option_oi', 'option_quote_1m')            # thetadl 写的三类
HIVE_SCHEMA = {'underlying': pl.String, 'year': pl.Int16, 'month': pl.Int8}
ENDPOINT_DATASET = {'option-eod': 'option_eod', 'put-eod': 'option_eod', 'option-oi': 'option_oi',
                    'option-quote': 'option_quote_1m'}
STAGING = '_staging'     # root 下下载器未完成块的目录名，不发布、不进 scan


def dataset_of(endpoint: str, params: dict | None = None) -> str | None:
    """thetadl 端点 → hive 数据集；不进 hive 的（股票 / 指数 EOD、at-time、非 1m 报价、events）返回 None。"""
    if endpoint == 'option-quote' and (params or {}).get('interval', '1m') != '1m':
        return None
    return ENDPOINT_DATASET.get(endpoint)


def month_dir(root: Path, dataset: str, sym: str, y: int, m: int) -> Path:
    """分区目录拼法的唯一定义处。"""
    return root / dataset / f'underlying={sym}' / f'year={y}' / f'month={m:02d}'


def audit(root: Path = EXTRA, datasets=DATASETS) -> list[tuple[str, list[str]]]:
    """同一分区里混入两种规格（文件名去掉 _YYYYMM 后不同，如 dte50 与 dte120）的分区：[(分区相对路径, 文件名)]。
    hive.scan 读整个分区，混入子集会读到重复行；thetadl 不往 hive 写子集，这里用来复查。"""
    out = []
    for ds in datasets:
        for dp, _, files in os.walk(root / ds):
            specs = {re.sub(r'_\d{6}$', '', f.rsplit('.', 1)[0]) for f in files if f.endswith(('.parquet', '.nodata'))}
            if len(specs) > 1:
                out.append((Path(dp).relative_to(root).as_posix(), sorted(files)))
    return out


def dirs(dataset: str, sym: str, root: Path = EXTRA, a: date | None = None, b: date | None = None) -> list[Path]:
    """某标的在 hive 数据集里的叶子月分区目录。thetadl / market 按目录列原名文件时用。
    给 a / b 时按目录名剪枝，只进与 [a, b] 相交的 year= / month= 分区：读一天只列 1 个目录，不列全段八十多个
    （thetadl._sources 每次约 45 → 3 ms，冷回测每单都要调，#114）。"""
    lo, hi = a or date.min, b or date.max
    top = root / dataset / f'underlying={sym}'
    out, stack = [], [(top, None)]
    while stack:
        d, year = stack.pop()
        try:
            subs = [e.name for e in os.scandir(d) if e.is_dir()]
        except FileNotFoundError:
            continue
        kept = []
        for n in subs:
            if n.startswith('year='):
                y = int(n[5:])
                if lo.year <= y <= hi.year:
                    kept.append((d / n, y))
            elif n.startswith('month=') and year is not None:
                if (lo.year, lo.month) <= (year, int(n[6:])) <= (hi.year, hi.month):
                    kept.append((d / n, year))
            else:
                kept.append((d / n, year))
        if subs:
            stack.extend(kept)
        elif d != top:
            out.append(d)
    return sorted(out)


def scan(dataset: str, root: Path = EXTRA) -> pl.LazyFrame:
    """读一个数据集；分区键 underlying / year / month 成列，按它们过滤只读命中的分区。"""
    return pl.scan_parquet(root / dataset / '**' / '*.parquet', hive_partitioning=True, hive_schema=HIVE_SCHEMA)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', choices=['audit'])
    ap.add_argument('--root', type=Path, default=EXTRA)
    args = ap.parse_args(argv)
    bad = audit(args.root)
    for part, files in bad:
        print(part, files)
    print(f'混入两种规格的分区：{len(bad)}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
