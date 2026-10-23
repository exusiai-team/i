"""把 data/yf/、data/ib/ 复制进 data/extra 的 hive 数据集（hive.path），复制后逐文件核对大小与 SHA-256。只复制、不删旧文件。
  <T>.parquet → yf_daily/underlying=<T>/   adj_<S> → yf_adj   raw_<S> → yf_raw   <T>_<iv>_ext → yf_<iv>
  earnings.parquet → yf_earnings/          <SYM>_<bar>_… (data/ib) → ib_<bar>/underlying=<SYM>/（原名）
python -B sellput/explore/hive_paths/migrate.py [--plan]
"""
import hashlib
import re
import shutil
import sys
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2 / 'download'))
import hive  # noqa: E402
from paths import DATA  # noqa: E402


def target(p: Path) -> Path:
    n, stem = p.name, p.stem
    if p.parent.name == 'ib':
        sym, bar = stem.split('_')[:2]
        return hive.path(f'ib_{bar}', sym, n)
    if n == 'earnings.parquet':
        return hive.path('yf_earnings', None, n)
    if m := re.fullmatch(r'(.+)_(1h|5m|1m)_ext', stem):
        return hive.path(f'yf_{m[2]}', m[1], f'{m[1]}.parquet')
    for pre, ds in (('adj_', 'yf_adj'), ('raw_', 'yf_raw')):
        if stem.startswith(pre):
            k = stem[len(pre):]
            return hive.path(ds, k, f'{k}.parquet')
    return hive.path('yf_daily', stem, n)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    src = sorted((DATA / 'yf').glob('*.parquet')) + sorted((DATA / 'ib').glob('*.parquet'))
    pairs = [(p, target(p)) for p in src]
    dst = [t for _, t in pairs]
    assert len(set(dst)) == len(dst), '两个源文件映射到同一目标'
    for p, t in pairs:
        print(p.relative_to(DATA).as_posix(), '→', t.relative_to(DATA).as_posix())
    if '--plan' in sys.argv:
        return 0
    for p, t in pairs:
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, t)
    bad = [p for p, t in pairs if p.stat().st_size != t.stat().st_size or sha(p) != sha(t)]
    print(f'复制 {len(pairs)} 个文件，大小与 SHA-256 不同 {len(bad)}', bad)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
