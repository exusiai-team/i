"""把 data/extra/theta/raw 下已有的 parquet 改写成 zstd level 19（thetadl.PARQUET），数据逐值不变。
python -B IB2/sellput/explore/theta_value/recompress.py [目录或文件 ...]

- 给 2026-10-08 改用 zstd 19 之前已下载的文件用；新下载的文件本来就是 zstd 19，改写后不会变小，原样跳过，所以可以重复运行。
- 改写前后整表 equals 比对（列、类型、空值、行序都相同）才替换；跳过续传分片 .parts/ 和写到一半的 .tmp。
- 运行前确认没有 thetadl 下载进程在跑（IB2/AGENTS.md 规则 5）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from manifest import T, THETA_EXTRA  # noqa: E402


def recompress(path: Path) -> int:
    """改写一个文件，返回省下的字节数（没变小则不替换，返回 0）。"""
    df = pl.read_parquet(path)
    tmp = path.with_suffix('.zstd19.tmp')
    try:
        df.write_parquet(tmp, **T.PARQUET)
        saved = path.stat().st_size - tmp.stat().st_size
        if saved <= 0:
            return 0
        if not pl.read_parquet(tmp).equals(df, null_equal=True):
            raise RuntimeError(f'{path}：改写后数据不一致，未替换')
        os.replace(tmp, path)
        return saved
    finally:
        tmp.unlink(missing_ok=True)


def main(argv=None):
    roots = [Path(p) for p in (argv if argv is not None else sys.argv[1:])] or [THETA_EXTRA]
    files = sorted(f for r in roots for f in ([r] if r.is_file() else r.rglob('*.parquet')) if '.parts' not in f.parts)
    changed = saved = 0
    for f in files:
        s = recompress(f)
        changed += s > 0
        saved += s
    print(f'{len(files)} 个文件，改写 {changed} 个，省 {saved / 1e6:.1f} MB')
    return 0


if __name__ == '__main__':
    sys.exit(main())
