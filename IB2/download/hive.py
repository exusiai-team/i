"""IB2 全部本地数据的唯一布局与读写入口（data/extra，HF bucket silverwolf-x/i 的 extra/ 镜像）。

  <数据集>/underlying=<SYM>/[year=YYYY/[month=MM/]]<原文件名>      分区深度按数据集固定（LAYOUT）
    month  option_quote_<iv> option_quoteb_<iv> option_greeks1_<iv> option_trade_quote option_at
    year   option_eod option_oi ohlc_1m（COMPACT：一个标的一年一个区间文件 <规格>_YYYYMM-YYYYMM，当年每月重写）
           option_events（财报事件期权 EOD，年取 entry）
    sym    yf_daily ib_<bar>（一个标的一两个文件）
ref/（日历、到期日、利率）不在 hive 布局里，由 thetaref 平铺读写。
每个（数据集，标的）只放一个超集规格（dte 最大、时间窗最宽、call+put），更小的 dte 在内存里过滤，不另存子集；
.nodata（该块确认无数据）、.gaps.json（服务端损坏而跳过的记录）与数据同在分区目录。

写：path(数据集, 标的, 文件名, 年, 月) 给路径（唯一拼路径处），write(df, …) 原子写 zstd 19。
读：scan(数据集, 标的, a, b) → LazyFrame：先按目录名剪出与 [a, b] 相交的分区（单日只列 1 个目录），
    再 scan_parquet(文件列表, hive_partitioning=True)，underlying / year / month 成列；不给标的则整数据集 glob（核对、探索用，
    每次要列全部文件，约 0.2 s）。files / dirs 是同一剪枝的文件 / 目录列表，给要按文件名挑文件、算指纹的调用方（thetadl、market）。

文件名的时间标签是单月 YYYYMM 或连续月份区间 YYYYMM-YYYYMM（span 解析）。COMPACT 的数据集由下载器按月写月文件，
写完调 compact(年目录) 把同一规格的连续月份原样拼成一个区间文件（小文件太多：三类原有约 1.56 万个，平均不到 0.5 MB）。

python download/hive.py audit                      # 列出混入两种规格或区间重叠的分区（应为空）
python download/hive.py compact [--dataset ...]    # 把 COMPACT 数据集的月文件并成年文件（迁移用；下载器写完会自己并）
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
LAYOUT = {'option_eod': 'year', 'option_oi': 'year', 'option_at': 'month', 'ohlc_1m': 'year', 'option_events': 'year',
          'yf_daily': 'sym', 'option_trade_quote': 'month'}
COMPACT = frozenset({'option_eod', 'option_oi', 'ohlc_1m'})   # 一个标的一年一个区间文件，当年每月重写（用户 2026-10-31）
_SPAN = re.compile(r'(?P<spec>.+)_(?P<a>\d{6})(?:-(?P<b>\d{6}))?\.(?P<ext>parquet|nodata)')
_KEYS = {'month': {'underlying': pl.String, 'year': pl.Int16, 'month': pl.Int8},
         'year': {'underlying': pl.String, 'year': pl.Int16}, 'sym': {'underlying': pl.String}}
_ENDPOINT = {'option-eod': 'option_eod', 'put-eod': 'option_eod', 'option-oi': 'option_oi', 'option-at-time': 'option_at',
             'events': 'option_events', 'option-trade-quote': 'option_trade_quote'}


def depth(dataset: str) -> str:
    """数据集的分区深度：LAYOUT，另有 option_quote_<iv>、option_greeks1_<iv>（按月）、ib_<bar>（按标的）三族。"""
    if dataset in LAYOUT:
        return LAYOUT[dataset]
    if dataset.startswith(('option_quote_', 'option_greeks1_', 'option_quoteb_')):
        return 'month'
    if dataset.startswith('ib_'):
        return 'sym'
    raise KeyError(f'未登记的数据集：{dataset}（加进 hive.LAYOUT）')


def dataset_of(endpoint: str, params: dict | None = None) -> str:
    """thetadl 端点 → 数据集。1 分钟报价是 option_quote_1m，其它间隔各一个 option_quote_<iv>。"""
    if endpoint == 'option-quote':
        return f"option_quote_{(params or {}).get('interval', '1m')}"
    if endpoint == 'option-greeks1':
        return f"option_greeks1_{(params or {}).get('interval', '1m')}"
    if endpoint == 'option-quote-band':
        return f"option_quoteb_{(params or {}).get('interval', '1s')}"
    return _ENDPOINT[endpoint]


def path(dataset: str, sym: str | None, name: str, y: int | None = None, m: int | None = None, root: Path = EXTRA) -> Path:
    """唯一的拼路径处：按数据集的分区深度放进 underlying= / year= / month= 目录。"""
    d = depth(dataset)
    p = root / dataset / f'underlying={sym}'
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
    if sym is None:
        src = root / dataset / '**' / pattern
    else:
        src = files(dataset, sym, a, b, root, pattern)
        if not src:
            raise FileNotFoundError(f'{dataset} 没有 {sym} 在 {a}..{b} 的文件（{root}）')
    return pl.scan_parquet(src, hive_partitioning=True, hive_schema=keys)


def read(dataset: str, sym: str | None = None, a: date | None = None, b: date | None = None, root: Path = EXTRA,
         pattern: str = '*.parquet') -> pl.DataFrame:
    """= scan(...).collect()，去掉分区键列：拿回与原文件同样的列（yfdata、ibdata 这类整文件读的调用方用）。"""
    keys = list(_KEYS[depth(dataset)])
    return scan(dataset, sym, a, b, root, pattern).drop(keys).collect()


def span(name: str) -> tuple[str, int, int, bool] | None:
    """文件名 → (规格, 起月, 止月, 是否 .nodata)，月份写成 YYYYMM 整数；时间标签不是 YYYYMM[-YYYYMM] 的返回 None。"""
    m = _SPAN.fullmatch(name)
    if not m:
        return None
    a = int(m['a'])
    return m['spec'], a, int(m['b'] or a), m['ext'] == 'nodata'


def tag(a: int, b: int) -> str:
    """span 的逆：单月 YYYYMM，多月 YYYYMM-YYYYMM。"""
    return f'{a}' if a == b else f'{a}-{b}'


def next_month(ym: int) -> int:
    return ym + 1 if ym % 100 < 12 else (ym // 100 + 1) * 100 + 1


def _sink(frames: list[pl.LazyFrame], out: Path):
    tmp = out.with_name(f'{out.name}.{os.getpid()}.tmp')
    try:
        pl.concat(frames, how='vertical').sink_parquet(tmp, maintain_order=True, **PARQUET)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _split_by_schema(run: list) -> list[list]:
    """连续月份按列结构再切段：2026-11-30 起新下的是 thetadatadx 原生格式，同一年里可能前几个月是官方 SDK 格式（DOWNLOAD.md 二），
    两种格式不拼进同一个区间文件。.nodata 跟着前一段走。"""
    out, cur, schema = [], [], None
    for it in run:
        if not it[2]:                        # 有数据
            s = tuple(pl.read_parquet_schema(it[3]).items())
            if cur and schema is not None and s != schema and _format(s) != _format(schema):
                out.append(cur)
                cur = []
            schema = s
        cur.append(it)
    if cur:
        out.append(cur)
    return out


def _format(schema: tuple) -> str:
    names = {k for k, _ in schema}
    return 'native' if 'ms_of_day' in names or 'created_ms_of_day' in names else 'official'


def compact(folder: Path, log=None) -> list[Path]:
    """把一个分区目录里同一规格的连续月份按月份顺序原样拼成一个区间文件 <规格>_<起月>-<止月>.parquet（列、类型、值、行序不变），
    逐个输入按行段切片核对与原文件逐值相同，才换上新文件、删掉输入；整段都没数据写 <规格>_<起月>-<止月>.nodata。
    被同目录更长区间完全覆盖的文件（上次换上新文件后没删完）直接删。月份不连续时各段分开拼（区间名不能盖住没下的月）。
    官方 SDK 格式与 thetadatadx 原生格式的月份分开拼（_split_by_schema）；同一格式里列类型前后不一致（供应商改过类型）
    时报 ValueError，不拼。返回新写的文件。"""
    say = log or (lambda _: None)
    groups: dict[str, list] = {}
    for e in os.scandir(folder):
        s = span(e.name) if e.is_file() else None
        if s:
            groups.setdefault(s[0], []).append((s[1], s[2], s[3], Path(e.path)))
    made = []
    for spec, items in sorted(groups.items()):
        items.sort(key=lambda x: (x[0], -x[1], x[2]))       # 同一区间有数据的排在 .nodata 前面，留它
        live, cover = [], 0
        for it in items:                     # 先长后短：被前面区间盖住的是残留
            if it[1] <= cover:
                say(f'删除被覆盖的残留 {it[3].name}')
                it[3].unlink()
                continue
            live.append(it)
            cover = it[1]
        runs, run = [], []
        for it in live:
            if run and it[0] != next_month(run[-1][1]):
                runs.append(run)
                run = []
            run.append(it)
        if run:
            runs.append(run)
        runs = [part for r in runs for part in _split_by_schema(r)]
        for run in runs:
            if len(run) < 2:
                continue
            a, b = run[0][0], run[-1][1]
            data = [it[3] for it in run if not it[2]]
            if not data:
                out = folder / f'{spec}_{tag(a, b)}.nodata'
                out.touch()
            else:
                out = folder / f'{spec}_{tag(a, b)}.parquet'
                schemas = {p: pl.read_parquet_schema(p) for p in data}
                if len({tuple(s.items()) for s in schemas.values()}) > 1:
                    raise ValueError(f'{folder} {spec} 各月列类型不一致，不合并：'
                                     f'{ {p.name: dict(s) for p, s in schemas.items()} }')
                tmp = _sink([pl.scan_parquet(p) for p in data], out)
                offset = 0
                try:
                    for p in data:
                        want = pl.read_parquet(p)
                        got = pl.scan_parquet(tmp).slice(offset, want.height).collect()
                        if not got.equals(want, null_equal=True):
                            raise ValueError(f'合并核对失败：{tmp.name} 第 {offset} 行起与 {p.name} 不同')
                        offset += want.height
                    if pl.scan_parquet(tmp).select(pl.len()).collect().item() != offset:
                        raise ValueError(f'合并核对失败：{tmp.name} 行数不是 {offset}')
                except BaseException:
                    tmp.unlink(missing_ok=True)
                    raise
                os.replace(tmp, out)
            for it in run:
                if it[3] != out:
                    it[3].unlink()
            say(f'{folder.name}/{out.name} ← {len(run)} 个文件')
            made.append(out)
    return made


def flatten(folder: Path):
    """迁移旧布局：年目录下的 month=MM/ 里的文件搬到年目录（os.replace，内容不变），搬空的月目录删掉。重名报错不覆盖。"""
    for sub in sorted(folder.glob('month=*')):
        for f in sorted(sub.iterdir()):
            dst = folder / f.name
            if dst.exists():
                raise FileExistsError(f'{dst} 已存在，不覆盖（{f}）')
            os.replace(f, dst)
        sub.rmdir()


def audit(root: Path = EXTRA) -> list[tuple[str, list[str]]]:
    """按月分区与 COMPACT 的数据集里，同一分区混入两种规格（文件名去掉时间标签后不同，如 dte50 与 dte120），
    或同一规格的月份区间重叠的分区：[(分区相对路径, 文件名)]。scan 读整个分区，两种情况都会读到重复行；这里用来复查。"""
    out = []
    for ds in sorted(e.name for e in os.scandir(root) if e.is_dir() and not e.name.startswith(('.', 'ref'))):
        try:
            if depth(ds) != 'month' and ds not in COMPACT:
                continue
        except KeyError:
            continue
        for dp, _, fs in os.walk(root / ds):
            spans = sorted(s for s in map(span, fs) if s)
            overlap = any(x[0] == y[0] and y[1] <= x[2] for x, y in zip(spans, spans[1:]))
            if len({s[0] for s in spans}) > 1 or overlap:
                out.append((Path(dp).relative_to(root).as_posix(), sorted(fs)))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', choices=['audit', 'compact'])
    ap.add_argument('--root', type=Path, default=EXTRA)
    ap.add_argument('--dataset', nargs='+', default=sorted(COMPACT), help='compact 的数据集，默认全部 COMPACT')
    args = ap.parse_args(argv)
    if args.cmd == 'compact':
        bad = [d for d in args.dataset if d not in COMPACT]
        if bad:
            raise SystemExit(f'{bad} 不是按年合并的数据集（COMPACT：{sorted(COMPACT)}）')
        n = 0
        for ds in args.dataset:
            for top in sorted((args.root / ds).glob('underlying=*')):
                for folder in dirs(ds, top.name.split('=', 1)[1], args.root):
                    flatten(folder)
                    n += len(compact(folder, print))
        print(f'写出区间文件：{n}')
        return 0
    bad = audit(args.root)
    for part, fs in bad:
        print(part, fs)
    print(f'混入两种规格或区间重叠的分区：{len(bad)}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
