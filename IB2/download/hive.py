"""data/extra（HF bucket silverwolf-x/i 的 extra/ 镜像）原地加出 hive 分区目录，每类只链超集（#113 PLAN.md）。

旧路径 <SYM>/、theta/raw/<SYM>/ 的文件按原名硬链接到：
  option_eod/underlying=SPY/year=2024/month=04/SPY_eod_dte120_202404.parquet
  option_oi/…   option_quote_1m/…（同上）
只收目标表里的这三类；时点（at-time）、股票 EOD、指数 EOD 不进 hive，留在旧路径（build 会清掉曾经建过的这三个目录里的链接）。
每个（数据类，标的）只链一个超集规格（dte 最大、时间窗最宽、call+put）；超集的 .nodata、.gaps.json 原样跟进分区目录。
只收整段已完成的文件（--through 月及以前、非 _partial）；当月区间文件、_partial、.progress.json 留在旧路径不动。
硬链接：内容与旧路径逐字节相同、不占额外空间。本模块只增加 hive 目录里的链接，不删旧路径（删除见 PLAN 步骤 3）。

读：hive.scan('option_quote_1m').filter(pl.col('underlying') == 'SPY')。分区里有 .nodata / .gaps.json，
polars 2.0 的 scan_parquet(目录) 会因扩展名不一报错，必须用 **/*.parquet glob（scan 已封装）。
"""
import argparse
import calendar
import os
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import EXTRA

NAME = re.compile(r'^(?P<sym>[A-Z]+)_(?P<tag>.+?)_(?P<a>\d{8}|\d{6})(?:_(?P<b>\d{8}))?(?P<partial>_partial)?\.(?P<ext>parquet|nodata)$')
# 标签 → (数据类, 规格)；规格 = (dte, 时间窗起, 时间窗止, 是否 call+put)，用来判断谁覆盖谁
TAGS = [
    (re.compile(r'eod_dte(\d+)'), 'option_eod', lambda m: (int(m[1]), None, None, True)),
    (re.compile(r'put_eod_dte(\d+)'), 'option_eod', lambda m: (int(m[1]), None, None, False)),
    (re.compile(r'oi_dte(\d+)'), 'option_oi', lambda m: (int(m[1]), None, None, True)),
    (re.compile(r'quote_1m_(\d{4})-(\d{4})_dte(\d+)'), 'option_quote_1m', lambda m: (int(m[3]), m[1], m[2], True)),
]
DATASETS = ('option_eod', 'option_oi', 'option_quote_1m')           # 目标表（用户 2026-10-22）里的三类
OUT_OF_TABLE = re.compile(r'(at\d{4}_dte\d+|stock_eod|index_eod)')   # 时点、股票 EOD、指数 EOD 不在目标表里：留在旧路径
OLD_HIVE = ('option_at', 'stock_eod', 'index_eod')                   # 曾经建过的 hive 目录，build 时清掉其中的链接
HIVE_SCHEMA = {'underlying': pl.String, 'year': pl.Int16, 'month': pl.Int8}
DIRECT_HIVE = ('ohlc_1m',)                                           # 下载器直接写成 hive 的数据集（futudata.py），build 不碰
NOT_SOURCES = set(DATASETS) | set(OLD_HIVE) | set(DIRECT_HIVE) | {'ref'}     # data/extra 下这些顶层目录不是旧路径


@dataclass
class Src:
    path: Path
    rel: str
    sym: str
    tag: str
    family: str
    spec: tuple
    start: date
    end: date
    partial: bool
    nodata: bool

    @property
    def period(self):
        return self.start.year, self.start.month

    @property
    def gaps(self) -> Path:
        return self.path.with_name(self.path.name.removesuffix('.parquet') + '.gaps.json')


def _day(s: str) -> date:
    return date(int(s[:4]), int(s[4:6]), int(s[6:]))


def _month_end(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def parse(path: Path, root: Path) -> Src:
    m = NAME.match(path.name)
    if not m:
        raise ValueError(f'认不出的文件名：{path}')
    for rx, family, spec in TAGS:
        t = rx.fullmatch(m['tag'])
        if t:
            break
    else:
        raise ValueError(f'认不出的数据类：{path}')
    a, b = m['a'], m['b']
    if len(a) == 6:
        start, end = date(int(a[:4]), int(a[4:]), 1), _month_end(int(a[:4]), int(a[4:]))
    else:
        start, end = _day(a), _day(b)
    return Src(path, path.relative_to(root).as_posix(), m['sym'], m['tag'], family, spec(t),
               start, end, bool(m['partial']), m['ext'] == 'nodata')


def _covers(a: tuple, b: tuple) -> bool:
    dte_a, lo_a, hi_a, both_a = a
    dte_b, lo_b, hi_b, both_b = b
    return ((dte_a is None or dte_a >= dte_b) and (lo_a is None or lo_a <= lo_b) and (hi_a is None or hi_a >= hi_b)
            and (both_a or not both_b))


def _superset(specs: set, key) -> tuple:
    best = [s for s in specs if all(_covers(s, o) for o in specs)]
    if not best:
        raise ValueError(f'{key} 没有能覆盖其余规格的超集：{sorted(specs, key=str)}')
    return best[0]


def dst_of(s: Src) -> str:
    year, month = s.period
    return f'{s.family}/underlying={s.sym}/year={year}/month={month:02d}/{s.path.name}'


def sources(root: Path) -> list[Src]:
    """旧路径 <SYM>/、theta/raw/<SYM>/ 下目标表里三类的数据文件与 .nodata（.progress.json、.gaps.json 不是数据）。"""
    out = []
    for top in sorted(os.listdir(root)):
        if top in NOT_SOURCES or not (root / top).is_dir():
            continue
        for dp, _, files in os.walk(root / top):
            for f in files:
                if f.endswith(('.parquet', '.nodata')) and '.parts' not in dp and not OUT_OF_TABLE.search(f):
                    out.append(parse(Path(dp) / f, root))
    return out


def plan(root: Path, through: tuple[int, int]) -> tuple[dict[str, Path], pl.DataFrame]:
    """返回（hive 相对路径 → 旧路径文件，被超集覆盖的文件表）。只读。
    只收 end ≤ through 月末、非 _partial 的文件；其余（当月区间、_partial）不链也不列入删除。"""
    last = _month_end(*through)
    links, groups, drop = {}, defaultdict(list), []
    for s in sources(root):
        if not s.partial and s.end <= last:
            groups[(s.family, s.sym)].append(s)
    for key, srcs in sorted(groups.items(), key=lambda kv: str(kv[0])):
        best = _superset({s.spec for s in srcs}, key)
        by_period = defaultdict(list)
        for s in srcs:
            by_period[s.period].append(s)
        for period, ps in sorted(by_period.items()):
            mine = sorted((s for s in ps if s.spec == best), key=lambda s: (s.rel.startswith('theta/'), s.rel))
            if not mine:
                raise ValueError(f'{key} {period} 只有子集、没有超集：{[s.rel for s in ps]}')
            keep = [mine[0]] + [s for s in mine[1:] if s.path.name != mine[0].path.name]   # 同规格不同名（如分段年文件）都留
            for s in keep:
                dst = dst_of(s)
                if dst in links:
                    raise ValueError(f'{dst} 有两个来源：{links[dst]}、{s.path}')
                links[dst] = s.path
                if s.gaps.exists():
                    links[dst_of(s).removesuffix('.parquet') + '.gaps.json'] = s.gaps
            for s in ps:
                if s not in keep:
                    kind = 'duplicate' if s.spec == best else 'subset'
                    drop.append(dict(src=s.rel, kind=kind, dataset=key[0], underlying=key[1],
                                     year=period[0], month=period[1], nodata=s.nodata,
                                     superset=[k.rel for k in keep], gaps=s.gaps.exists()))
    schema = dict(src=pl.String, kind=pl.String, dataset=pl.String, underlying=pl.String, year=pl.Int16,
                  month=pl.Int8, nodata=pl.Boolean, superset=pl.List(pl.String), gaps=pl.Boolean)
    return links, pl.DataFrame(drop, schema=schema)


def _check_schemas(links: dict[str, Path]):
    """同一数据集的所有 parquet 列名与类型必须一致，否则 scan 整个数据集会报错。"""
    seen = {}
    for dst, p in links.items():
        if p.suffix != '.parquet':
            continue
        ds, s = dst.split('/')[0], pl.read_parquet_schema(p)
        first = seen.setdefault(ds, (dst, s))
        if first[1] != s:
            raise ValueError(f'{ds} 列不一致：{first[0]} {dict(first[1])} vs {dst} {dict(s)}')


def build(root: Path = EXTRA, through: tuple[int, int] | None = None) -> pl.DataFrame:
    """把 root 下的 hive 目录同步成 plan(root)：缺的建硬链接，hive 目录里多余或指向别处的链接移除。旧路径不动。"""
    root = root.resolve()
    through = through or _last_month()
    links, drop = plan(root, through)
    _check_schemas(links)
    for ds in DATASETS + OLD_HIVE:
        for dp, _, files in os.walk(root / ds):
            for f in files:
                p = Path(dp) / f
                rel = p.relative_to(root).as_posix()
                if rel not in links or not os.path.samefile(p, links[rel]):
                    p.unlink()
    for rel, s in links.items():
        p = root / rel
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            os.link(s, p)
    for ds in DATASETS + OLD_HIVE:
        for dp, dirs, files in os.walk(root / ds, topdown=False):
            if not os.listdir(dp):
                os.rmdir(dp)
    return drop


def _sha256(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 24), b''):
            h.update(b)
    return h.hexdigest()


def _within(s: Src) -> pl.Expr:
    """超集里与子集 s 同口径的行：dte ≤ N（到期日 − 交易日）、时间窗两端都含、put 版只要 put。只用于报告行数和缩小比对范围。"""
    ts = pl.col('created' if s.family == 'option_eod' else 'timestamp')
    dte, lo, hi, both = s.spec
    cond = (pl.col('expiration').str.to_date('%Y-%m-%d') - ts.dt.date()).dt.total_days() <= dte
    if lo:
        t = ts.dt.time()
        cond &= (t >= pl.time(int(lo[:2]), int(lo[2:]))) & (t <= pl.time(int(hi[:2]), int(hi[2:])))
    if not both:
        cond &= pl.col('right').str.to_uppercase().str.starts_with('P')
    return cond


def _row_hash(lf: pl.LazyFrame) -> pl.Series:
    return lf.select(pl.struct(pl.all()).hash().alias('h')).collect(engine='streaming')['h']


def check(root: Path, row: dict) -> dict:
    """被覆盖文件 row['src'] 能否删：duplicate 比 SHA-256；subset 要求它的每一行（全部列）都在超集里。"""
    s, sup = parse(root / row['src'], root), [root / r for r in row['superset']]
    out = dict(src=row['src'], kind=row['kind'], rows_s=None, rows_p_within=None, missing=None, missing_in_full=None, ok=False)
    if row['kind'] == 'duplicate':
        out['ok'] = all(p.name == s.path.name for p in sup) and _sha256(s.path) == _sha256(sup[0])
        return out
    p_data = [p for p in sup if p.suffix == '.parquet']
    if s.nodata:
        out['rows_s'] = 0
        out['rows_p_within'] = pl.scan_parquet(p_data).filter(_within(s)).select(pl.len()).collect().item() if p_data else 0
        out['ok'] = out['rows_p_within'] == 0
        return out
    hs = _row_hash(pl.scan_parquet(s.path))
    out['rows_s'] = len(hs)
    if not p_data:
        out['missing'] = len(hs)
        return out
    within = _row_hash(pl.scan_parquet(p_data).filter(_within(s)))
    out['rows_p_within'] = len(within)
    miss = hs.filter(~hs.is_in(within.unique()))
    out['missing'] = len(miss)
    if len(miss):                                        # 口径过滤可能把边界行筛掉了：到整个超集里再找一遍
        full = _row_hash(pl.scan_parquet(p_data)).unique()
        out['missing_in_full'] = int((~miss.is_in(full)).sum())
    out['ok'] = out['missing'] == 0 or out['missing_in_full'] == 0
    return out


CHECK_SCHEMA = dict(src=pl.String, kind=pl.String, rows_s=pl.Int64, rows_p_within=pl.Int64, missing=pl.Int64,
                    missing_in_full=pl.Int64, ok=pl.Boolean)


def verify(root: Path, drop: pl.DataFrame, out: Path, log=print) -> pl.DataFrame:
    """逐个核对 drop 表，每 50 个落盘一次（中断后从已核对的继续）。"""
    done = pl.read_parquet(out) if out.exists() else None
    seen = set(done['src']) if done is not None else set()
    rows = [] if done is None else done.to_dicts()
    todo = [r for r in drop.sort('superset').to_dicts() if r['src'] not in seen]   # 同一超集相邻，文件系统缓存能复用
    for i, r in enumerate(todo, 1):
        rows.append(check(root, r))
        if i % 50 == 0 or i == len(todo):
            pl.DataFrame(rows, schema=CHECK_SCHEMA).write_parquet(out)
            bad = sum(not x['ok'] for x in rows)
            log(f'{len(rows)}/{len(rows) - i + len(todo)} checked, not ok {bad}')
    return pl.DataFrame(rows, schema=CHECK_SCHEMA)


def _last_month() -> tuple[int, int]:
    t = date.today()
    return (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)


ENDPOINT_DATASET = {'option-eod': 'option_eod', 'put-eod': 'option_eod', 'option-oi': 'option_oi',
                    'option-quote': 'option_quote_1m'}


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


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--root', type=Path, default=EXTRA)
    ap.add_argument('--through', default=None, help='收到哪个月（YYYY-MM），默认上个月')
    ap.add_argument('--plan', action='store_true', help='只列计划，不建链接')
    ap.add_argument('--drop-out', type=Path, help='被超集覆盖的文件表写到这里（parquet）')
    ap.add_argument('--verify', type=Path, help='读 --drop-out 的表逐个核对，结果写到这里（可续跑）')
    args = ap.parse_args()
    if args.verify:
        res = verify(args.root.resolve(), pl.read_parquet(args.drop_out), args.verify, log=lambda m: print(m, flush=True))
        with pl.Config(tbl_rows=-1, tbl_width_chars=200):
            print(res.group_by('kind', 'ok').agg(pl.len(), pl.sum('missing'), pl.sum('missing_in_full')).sort('kind', 'ok'))
            print(res.filter(~pl.col('ok')))
        return
    through = tuple(map(int, args.through.split('-'))) if args.through else _last_month()
    if args.plan:
        links, drop = plan(args.root.resolve(), through)
    else:
        drop = build(args.root, through)
        links = plan(args.root.resolve(), through)[0]
    if args.drop_out:
        args.drop_out.parent.mkdir(parents=True, exist_ok=True)
        drop.write_parquet(args.drop_out)
    kinds = defaultdict(int)
    for rel in links:
        kinds[(rel.split('/')[0], Path(rel).suffix if not rel.endswith('.gaps.json') else '.gaps.json')] += 1
    for k, v in sorted(kinds.items()):
        print('link', *k, v)
    size = sum((args.root / r).stat().st_size for r in drop['src'])
    print('drop', drop.height, f'{size / 1e9:.2f} GB')
    with pl.Config(tbl_rows=-1, tbl_width_chars=200):
        print(drop.with_columns(tag=pl.col('src').str.extract(r'/[A-Z]+_(.+?)_\d{6}'))
              .group_by('kind', 'dataset', 'tag', 'nodata').len().sort('kind', 'dataset', 'tag'))


if __name__ == '__main__':
    main()
