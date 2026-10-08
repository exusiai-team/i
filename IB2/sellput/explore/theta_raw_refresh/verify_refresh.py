"""只读验收：全部请求完成、旧快照未变、原始文件哈希、研究读取不改行情。
python -B IB2/sellput/explore/theta_raw_refresh/verify_refresh.py
"""
import hashlib
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'download'))
import thetadl as T
from paths import THETA_LEGACY


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    manifest = json.loads((HERE / 'manifest.json').read_text(encoding='utf-8'))
    progress = json.loads((HERE / 'progress.json').read_text(encoding='utf-8'))
    jobs = [T.Job(r['endpoint'], r['sym'], date.fromisoformat(r['start']), date.fromisoformat(r['end']),
                  Path(r['path']), r['params'], r['partial']) for r in manifest['jobs']]
    missing = [str(j.out) for j in jobs if not j.done()]
    changed_legacy = [r['path'] for r in manifest['legacy'] if sha(THETA_LEGACY / r['path']) != r['sha256']]
    verified = progress.get('verified', {})
    changed_raw = [name for name, r in verified.items() if sha(T.CACHE / name) != r['sha256']]
    raw_files = [j.out for j in jobs if j.out.exists()]
    schemas = {str(p.relative_to(T.CACHE)): {k: str(v) for k, v in T.pl.read_parquet_schema(p).items()} for p in raw_files}
    bad_raw = [name for name, schema in schemas.items() if 'created' not in schema or 'date' in schema]
    unverified_raw = [name for name in schemas if verified.get(name, {}).get('sdk_frame_equal') is not True]
    missing_scope = []
    if not missing:
        cutoff = max(j.b for j in jobs)
        for record in manifest['legacy']:
            relative = Path(record['path'])
            if relative.parts[0] == 'earn':
                continue
            sym = relative.parts[0]
            parsed = T._parse_name(sym, relative.stem)
            if parsed is None:
                continue
            ep, params, (a, b), _ = parsed
            b = min(b, cutoff)
            wanted = T.Job(ep, sym, a, b, T.CACHE / sym / '_verify.parquet', params)
            through, _ = T._cover(T._sources(wanted), a, b)
            if through < b:
                missing_scope.append(record['path'])
    report = {'checked_utc': datetime.now(timezone.utc).isoformat(), 'total': len(jobs),
              'complete': len(jobs) - len(missing), 'missing': missing, 'changed_legacy': changed_legacy,
              'changed_raw': changed_raw, 'bad_raw_schema': bad_raw, 'unverified_raw': unverified_raw,
              'missing_legacy_scope': missing_scope,
              'raw_parquets': len(raw_files), 'sdk_frame_equality_records': len(verified), 'consumer_checks': []}
    if not any((missing, changed_legacy, changed_raw, bad_raw, unverified_raw, missing_scope)):
        sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent / 'opt')]
        import options, margin, data, earn_bt
        probes = [
            ('put', lambda: options.load_put_eod('IWM', date(2023, 6, 1), date(2026, 9, 24), 45, download=False)),
            ('option', lambda: data.load('QQQ', 50, date(2024, 1, 1), date(2025, 12, 31))),
            ('stock', lambda: margin._theta_stock('SOXL', date(2023, 6, 1), date(2026, 9, 24), download=False)),
        ]
        event = next((j for j in jobs if j.endpoint == 'events' and j.out.exists()), None)
        if event:
            probes.append(('event', lambda: earn_bt.load_event(event.sym, event.a)))
        with patch.object(T, 'make_client', side_effect=AssertionError('verification must stay offline')):
            for name, call in probes:
                df = call()
                if df is None or df.is_empty():
                    raise AssertionError(f'empty consumer output: {name}')
                report['consumer_checks'].append({'reader': name, 'rows': df.height, 'columns': df.columns})
        report['changed_after_read'] = [name for name, r in verified.items() if sha(T.CACHE / name) != r['sha256']]
    report['passed'] = not any((missing, changed_legacy, changed_raw, bad_raw, unverified_raw, missing_scope, report.get('changed_after_read')))
    T._atomic_json(report, HERE / 'verification.json')
    print(json.dumps({k: v for k, v in report.items() if k != 'missing'}, ensure_ascii=False, default=str))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
