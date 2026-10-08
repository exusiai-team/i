"""重新下载旧缓存代表的请求范围；只读旧目录，完整原始响应写入 data/theta/raw。
python -B IB2/sellput/explore/theta_raw_refresh/refresh.py [--plan]
清单/进度留在本探索目录；重跑只补未完成任务，不保存派生子集。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'download'))
import thetadl as T
from paths import THETA_LEGACY


def inventory():
    jobs, stocks, legacy = [], {}, []
    for folder in sorted(THETA_LEGACY.iterdir()):
        if not folder.is_dir() or folder.name in ('raw', 'earn'):
            continue
        for p in sorted(folder.iterdir()):
            if p.suffix not in ('.parquet', '.nodata'):
                continue
            parsed = T._parse_name(folder.name, p.stem)
            if parsed is None:
                continue
            ep, params, (a, b), partial = parsed
            legacy.append({'path': str(p.relative_to(THETA_LEGACY)), 'bytes': p.stat().st_size,
                           'sha256': hashlib.sha256(p.read_bytes()).hexdigest()})
            b = min(b, T.last_complete_day())
            if a > b:
                continue
            if ep == 'stock-eod':
                lo, hi = stocks.get(folder.name, (a, b))
                stocks[folder.name] = min(lo, a), max(hi, b)
            else:
                stem = p.stem.removesuffix('_partial')
                jobs.append(T.Job(ep, folder.name, a, b, T.CACHE / folder.name / (stem + '.parquet'),
                                  params, partial))
    # 股票按当前下载器的自然年边界去重；不从旧数据生成任何原始文件。
    stock_jobs = []
    for sym, (a, b) in stocks.items():
        if b.year == T.last_complete_day().year:
            b = T.last_complete_day()
        stock_jobs += T.plan_series('stock-eod', [sym], a, b, 'year', {}, T.CACHE)
    # 原始超集已在下载队列里时，不再请求重复子集；消费者读取时选择。
    unique = {str(j.out): j for j in jobs}
    candidates = list(unique.values())
    kept = [j for j in candidates if not any(
        other is not j and other.sym == j.sym and other.a <= j.a and other.b >= j.b
        and T._superset(other.endpoint, other.params, j)
        and (not T._superset(j.endpoint, j.params, other) or str(other.path) < str(j.path))
        for other in candidates)]
    ev_path = THETA_LEGACY / 'earn' / '_events.parquet'
    event_jobs = []
    if ev_path.exists():
        ev = pl.read_parquet(ev_path)
        # 事件表是研究输入，不是供应商行情，原样复制到探索目录。
        manifest = HERE / '_events.parquet'
        if not manifest.exists():
            manifest.write_bytes(ev_path.read_bytes())
        all_events = T.plan_events(manifest, {'max_dte': 21, 'right': 'both'}, T.CACHE / 'earn')
        for j in all_events:
            old = THETA_LEGACY / 'earn' / j.path.name
            marker = old.with_suffix('.nodata')
            if old.exists() or marker.exists():
                p = old if old.exists() else marker
                legacy.append({'path': str(p.relative_to(THETA_LEGACY)), 'bytes': p.stat().st_size,
                               'sha256': hashlib.sha256(p.read_bytes()).hexdigest()})
                event_jobs.append(j)
    # 先完成股票及研究主标的，再补其余期权和事件；网络并发始终为 1。
    priority = {'IWM': 0, 'QQQ': 1, 'SPY': 2, 'SOXL': 3, 'NVDA': 4, 'TSLA': 5, 'TQQQ': 6}
    kept.sort(key=lambda j: (priority.get(j.sym, 20), j.sym, j.a))
    return stock_jobs + kept + event_jobs, legacy, len(candidates) - len(kept)


def describe(j):
    return {'endpoint': j.endpoint, 'sym': j.sym, 'start': str(j.a), 'end': str(j.b),
            'params': j.params, 'partial': j.partial, 'path': str(j.path)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--plan', action='store_true')
    args = ap.parse_args()
    jobs, legacy, subsets = inventory()
    manifest_path = HERE / 'manifest.json'
    previous = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else {}
    original = {r['path']: r for r in previous.get('legacy', [])}
    current = {r['path']: r for r in legacy}
    changed = [name for name, record in original.items() if current.get(name) != record]
    if changed:
        raise RuntimeError(f'legacy changed since initial inventory: {changed}')
    now = datetime.now(timezone.utc).isoformat()
    T._atomic_json({'created_utc': previous.get('created_utc', now), 'planned_utc': now, 'legacy': legacy,
                    'read_time_subsets': subsets, 'jobs': [describe(j) for j in jobs]}, manifest_path)
    print(f'legacy={len(legacy)} jobs={len(jobs)} read_time_subsets={subsets} cached={sum(j.done() for j in jobs)}', flush=True)
    if args.plan:
        return 0
    verified = {}
    report = HERE / 'progress.json'
    if report.exists():
        verified = json.loads(report.read_text(encoding='utf-8')).get('verified', {})

    def progress(stats=None):
        pending = [describe(j) for j in jobs if not j.done()]
        T._atomic_json({'updated_utc': datetime.now(timezone.utc).isoformat(), 'total': len(jobs),
                       'complete': len(jobs) - len(pending), 'remaining': len(pending),
                       'pending': pending, 'verified': verified, 'stats': stats}, report)

    class VerifiedDownloader(T.Downloader):
        def _save(self, job, df, t0):
            result = super()._save(job, df, t0)
            if df is not None and df.height:
                saved = pl.read_parquet(job.out)
                assert_frame_equal(saved, df, check_exact=True)
                verified[str(job.out.relative_to(T.CACHE))] = {
                    'rows': saved.height, 'schema': {k: str(v) for k, v in saved.schema.items()},
                    'sha256': hashlib.sha256(job.out.read_bytes()).hexdigest(), 'sdk_frame_equal': True}
            progress()
            return result

    with T.SingleSession():
        progress()
        stats = VerifiedDownloader(T.make_client(), log=lambda s: print(s, flush=True)).run(jobs)
        changed = [r['path'] for r in legacy if hashlib.sha256(
            (THETA_LEGACY / r['path']).read_bytes()).hexdigest() != r['sha256']]
        stats['legacy_changed'] = changed
        progress(stats)
        if changed:
            raise RuntimeError(f'legacy changed: {changed}')
    return int(bool(stats['fail'] or stats['stopped'] or any(not j.done() for j in jobs)))


if __name__ == '__main__':
    sys.exit(main())
