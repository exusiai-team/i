"""把 hive 里官方 thetadata SDK 格式的原始文件就地转成 thetadatadx 原生格式（DOWNLOAD.md 二 B5：下载机本地转换，不重下）。
python download/convert.py [--root data/extra] [--dataset option_eod ...] [--sym QQQ ...] [--workers 2] [--plan]

- 只处理期权原始数据集：option_eod、option_events（EOD 格式）、option_oi、option_quote_<iv>、option_at（报价格式）；
  已是原生格式的文件跳过，可以重复跑。
- 映射（与 tdxclient 文件头的规则互逆）：美东墙钟拆成 date（YYYYMMDD）+ ms_of_day / created_ms_of_day / last_trade_ms_of_day；
  expiration 'YYYY-MM-DD' → 整数；'CALL' / 'PUT' → 'C' / 'P'；价格与行权价去掉官方解码的浮点尾差（round(4)，取最近的双精度）；
  NaN（服务端"没有价格"）→ 0；整数列 Int32（EOD 的 volume、count 是 Int64）；列序同 thetadatadx 的输出。
- 每个文件先写临时文件，再按行段把临时文件经 tdxclient.to_official 转回官方格式，与原文件逐值比（NaN 相等）；
  全部相同才替换原文件，不同就删临时文件、报错、原文件不动。一个文件内存只装一段（默认 200 万行）。
- 落盘 zstd 19（hive.PARQUET），文件名不变；换完后 thetadl 的视图自动按原生格式读（两种格式视图逐值相同）。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hive  # noqa: E402
import tdxclient  # noqa: E402
from paths import EXTRA  # noqa: E402

NY = 'America/New_York'
_I = pl.Int32
# 原生列序与类型（2026-11-30 由 thetadatadx 实际下载的文件导出）
_NBBO = {'bid_size': _I, 'bid_exchange': _I, 'bid': pl.Float64, 'bid_condition': _I,
         'ask_size': _I, 'ask_exchange': _I, 'ask': pl.Float64, 'ask_condition': _I}
_TAIL = {'date': _I, 'expiration': _I, 'strike': pl.Float64, 'right': pl.String}
NATIVE = {
    'eod': {'symbol': pl.String, 'created_ms_of_day': _I, 'last_trade_ms_of_day': _I, 'open': pl.Float64,
            'high': pl.Float64, 'low': pl.Float64, 'close': pl.Float64, 'volume': pl.Int64, 'count': pl.Int64,
            **_NBBO, **_TAIL},
    'oi': {'symbol': pl.String, 'ms_of_day': _I, 'open_interest': _I, **_TAIL},
    'quote': {'symbol': pl.String, 'ms_of_day': _I, **_NBBO, **_TAIL},
}
_PRICES = ('open', 'high', 'low', 'close', 'bid', 'ask', 'strike')
DATASETS = ('option_eod', 'option_events', 'option_oi', 'option_at')   # 另加 option_quote_<iv> 一族
SLICE = 2_000_000


def kind_of(dataset: str) -> str | None:
    if dataset in ('option_eod', 'option_events'):
        return 'eod'
    if dataset == 'option_oi':
        return 'oi'
    if dataset == 'option_at' or dataset.startswith('option_quote_'):
        return 'quote'
    return None


def is_official(schema) -> bool:
    return ('created' in schema or 'timestamp' in schema) and 'ms_of_day' not in schema


def _wall(c: str) -> pl.Expr:
    return pl.col(c).dt.convert_time_zone(NY).dt.replace_time_zone(None)


def _ms(c: str) -> pl.Expr:
    w = _wall(c)
    return (w - w.dt.truncate('1d')).dt.total_milliseconds()


def _ymd(c: str) -> pl.Expr:
    w = _wall(c)
    return w.dt.year().cast(pl.Int32) * 10000 + w.dt.month().cast(pl.Int32) * 100 + w.dt.day().cast(pl.Int32)


def to_native(lf: pl.LazyFrame, kind: str) -> pl.LazyFrame:
    """官方格式 → 原生格式（惰性）。"""
    t = 'created' if kind == 'eod' else 'timestamp'
    cols = {'date': _ymd(t),
            'expiration': pl.col('expiration').str.replace_all('-', '').cast(pl.Int32),
            'right': pl.col('right').replace_strict({'CALL': 'C', 'PUT': 'P'}, default=pl.col('right'))}
    if kind == 'eod':
        cols['created_ms_of_day'] = _ms('created')
        cols['last_trade_ms_of_day'] = _ms('last_trade')
    else:
        cols['ms_of_day'] = _ms('timestamp')
    names = lf.collect_schema().names()
    for c in _PRICES:
        if c in names:
            # 最近的双精度（价格至多四位小数）。不要写成 (x * 10000).round() / 10000：eager 下 polars 会把除法改成乘 0.0001，
            # 又留下尾差（2026-11-30 实测 130.17000000000002）；round(4) 惰性、eager 都对
            cols[c] = pl.col(c).fill_nan(0.0).round(4)
    return lf.with_columns(**cols).select(pl.col(c).cast(dt) for c, dt in NATIVE[kind].items())


def convert_file(path: Path, kind: str, sym: str, slice_rows: int = SLICE) -> tuple[str, int, float]:
    """就地转换一个文件，逐段核对；返回 (状态, 行数, 秒)。状态：converted / skipped（已是原生）。核对不过抛 ValueError。"""
    t0 = time.monotonic()
    if not is_official(pl.read_parquet_schema(path)):
        return 'skipped', 0, 0.0
    tmp = path.with_suffix('.native.tmp')
    try:
        to_native(pl.scan_parquet(path), kind).sink_parquet(tmp, **hive.PARQUET)
        n_old = pl.scan_parquet(path).select(pl.len()).collect().item()
        n_new = pl.scan_parquet(tmp).select(pl.len()).collect().item()
        if n_old != n_new:
            raise ValueError(f'{path.name}：行数 {n_old} → {n_new}')
        for off in range(0, n_old, slice_rows):
            orig = pl.scan_parquet(path).slice(off, slice_rows).collect()
            # 官方 EOD 不出现 NaN、to_official 对 EOD 也不还原 NaN：原文件若有 NaN，这里会报不同，文件不动
            native = pl.scan_parquet(tmp).slice(off, slice_rows).collect()
            tails = native.select(pl.sum_horizontal((pl.col(c) != pl.col(c).round(4)).sum()
                                                    for c in _PRICES if c in native.columns)).item()
            if tails:
                raise ValueError(f'{path.name} 第 {off} 行起：原生价格里还有 {tails} 个浮点尾差')
            back = tdxclient.to_official(native, kind, sym)
            try:
                assert_frame_equal(back, orig, check_exact=True)
            except AssertionError as e:
                raise ValueError(f'{path.name} 第 {off} 行起转回官方格式与原文件不同：{str(e)[:300]}') from None
        os.replace(tmp, path)
        return 'converted', n_old, time.monotonic() - t0
    finally:
        tmp.unlink(missing_ok=True)


def targets(root: Path, datasets=None, syms=None) -> list[tuple[Path, str, str]]:
    """(文件, kind, 标的)。"""
    out = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        kind = kind_of(d.name)
        if kind is None or (datasets and d.name not in datasets):
            continue
        for u in sorted(d.glob('underlying=*')):
            sym = u.name.split('=', 1)[1]
            if syms and sym not in syms:
                continue
            out += [(f, kind, sym) for f in sorted(u.rglob('*.parquet'))]
    return out


def _run(args):
    path, kind, sym = args
    return convert_file(Path(path), kind, sym)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', type=Path, default=EXTRA)
    ap.add_argument('--dataset', nargs='+', default=None)
    ap.add_argument('--sym', nargs='+', default=None)
    ap.add_argument('--workers', type=int, default=2, help='并行进程数（每个进程内存约随 --slice 行数，200 万行约 1–2 GB）')
    ap.add_argument('--plan', action='store_true', help='只数要转的文件与字节，不写')
    a = ap.parse_args(argv)
    todo = [(str(f), k, s) for f, k, s in targets(a.root, a.dataset, a.sym) if is_official(pl.read_parquet_schema(f))]
    size = sum(os.path.getsize(f) for f, _, _ in todo)
    print(f'要转换 {len(todo)} 个文件，{size / 1e9:.2f} GB（{a.root}）', flush=True)
    if a.plan or not todo:
        return 0
    bad = 0
    with ProcessPoolExecutor(a.workers) as ex:
        futs = {ex.submit(_run, t): t for t in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            f = Path(futs[fut][0])
            try:
                state, rows, sec = fut.result()
                print(f'[{i}/{len(todo)}] {state} {f.relative_to(a.root)} {rows:,} 行 {sec:.1f}s', flush=True)
            except Exception as e:  # noqa: BLE001
                bad += 1
                print(f'[{i}/{len(todo)}] 失败 {f.relative_to(a.root)}：{e}', flush=True)
    print(f'完成：失败 {bad}', flush=True)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
