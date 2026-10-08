"""真实 ThetaData A/B 基准；只在显式运行 main 时联网。

同一 SDK 会话、相同历史区间、每次独立空缓存，各轮轮换版本顺序。
变体：baseline（旧文件，默认 RPM）、baseline-rpm0（旧文件，不限速）、candidate（当前 thetadl）。
baseline 与 baseline-rpm0 的差是限速的影响；baseline-rpm0 与 candidate 的差是其余调度改动的影响。
同一请求的服务端耗时波动可达 ±50%，小于这个量级的差异要靠配对重复测量，不能凭 3 轮中位数下结论。
结果与请求轨迹保存到 --out；下载结果位于 TemporaryDirectory，不覆盖研究数据。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import platform
import statistics
import sys
import tempfile
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "download"))
import thetadl as T

WORKLOADS = ('short-stock', 'option-weeks')


def load_baseline(path):
    spec = importlib.util.spec_from_file_location('theta_benchmark_baseline', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class ObservedClient:
    """只观察真实 SDK 请求（含收流），不缓存、不重试、不改变请求参数。"""
    def __init__(self, client):
        self.client = client
        self.calls = []
        self.active = self.peak = 0
        self.mutex = threading.Lock()

    def _call(self, method, params):
        started = time.monotonic()
        record = {'method': method, 'params': {k: str(v) if isinstance(v, date) else v for k, v in params.items()},
                  'started_utc': datetime.now(timezone.utc).isoformat()}
        with self.mutex:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            frame = getattr(self.client, method)(**params)
            record['rows'] = frame.height
            return frame
        except Exception as error:
            record['error'] = f'{type(error).__name__}: {str(error)[:300]}'
            raise
        finally:
            record['seconds'] = time.monotonic() - started
            with self.mutex:
                self.active -= 1
                self.calls.append(record)

    def stock_history_eod(self, symbol, start_date, end_date):
        return self._call('stock_history_eod', dict(symbol=symbol, start_date=start_date, end_date=end_date))

    def option_history_eod(self, **kwargs):
        return self._call('option_history_eod', kwargs)


def workload(name, root):
    if name == 'short-stock':
        return [T.Job('stock-eod', sym, date(2026, 9, 25), date(2026, 9, 25), root / f'{sym}.parquet')
                for sym in ('QQQ', 'SPY', 'IWM', 'AAPL')]
    if name == 'option-weeks':
        # 4 个连续交易周：多任务时才能看出"收完即发下一请求"与后台解码的重叠
        return [T.Job('option-eod', 'QQQ', date(2026, 8, day), date(2026, 8, day + 4),
                      root / f'QQQ_{day}.parquet', {'max_dte': 60, 'right': 'both'}) for day in (3, 10, 17, 24)]
    raise ValueError(name)


def canonical(frame, endpoint):
    keys = ['date'] if endpoint == 'stock-eod' else ['date', 'expiration', 'right', 'strike']
    return frame.sort(keys).rechunk()


def fingerprint(frame):
    schema = json.dumps({k: str(v) for k, v in frame.schema.items()}, sort_keys=True)
    return hashlib.sha256(schema.encode() + frame.write_csv().encode()).hexdigest()


def summarize(trials):
    summary = {}
    for name in dict.fromkeys(t['workload'] for t in trials):
        group = [t for t in trials if t['workload'] == name]
        by_variant = {}
        for variant in dict.fromkeys(t['variant'] for t in group):
            rows = [t for t in group if t['variant'] == variant]
            values = [t['wall_seconds'] for t in rows]
            drain = [sum(c['seconds'] for c in t['calls']) for t in rows]
            by_variant[variant] = {'samples': len(values), 'median_seconds': statistics.median(values),
                                   'min_seconds': min(values), 'max_seconds': max(values),
                                   'median_sdk_call_seconds': statistics.median(drain),
                                   'median_outside_sdk_seconds': statistics.median(w - d for w, d in zip(values, drain)),
                                   'total_requests': sum(t['stats']['requests'] for t in rows),
                                   'peak_concurrency': max(t['peak_concurrency'] for t in rows)}
        base = by_variant.get('baseline', {}).get('median_seconds')
        for variant, row in by_variant.items():
            if base:
                row['speedup_vs_baseline'] = base / row['median_seconds']
        summary[name] = by_variant
    return summary


def run_benchmark(baseline_path, output, rounds=3, names=WORKLOADS):
    baseline = load_baseline(baseline_path)
    variants = {'baseline': (baseline, baseline.DEFAULT_RPM), 'baseline-rpm0': (baseline, 0.0),
                'candidate': (T, T.DEFAULT_RPM)}
    order = list(variants)
    if rounds < len(order):
        raise ValueError(f'至少 {len(order)} 轮，使每个版本在每个位置各出现一次')
    result = {
        'status': 'running', 'started_utc': datetime.now(timezone.utc).isoformat(),
        'baseline_file': str(baseline_path.resolve()),
        'baseline_sha256': hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        'candidate_sha256': hashlib.sha256(Path(T.__file__).read_bytes()).hexdigest(),
        'python': platform.python_version(), 'platform': platform.platform(),
        'sdk_version': importlib.metadata.version('thetadata'),
        'variants': {k: {'rpm': rpm, 'workers': 2} for k, (_, rpm) in variants.items()},
        'method': 'same SDK session; fresh local cache per trial; rotating variant order; auth/warmup excluded; '
                  'full-frame equality across variants',
        'rounds': rounds, 'trials': [],
    }
    references = {}
    output.parent.mkdir(parents=True, exist_ok=True)
    T._atomic_json(result, output)
    try:
        with T.SingleSession(), tempfile.TemporaryDirectory(prefix='theta-live-bench-') as tmp:
            client = T.make_client()
            with T.request_slot(0):
                warm = client.stock_history_eod('QQQ', date(2026, 9, 25), date(2026, 9, 25))
            result['warmup_rows'] = warm.height
            for name in names:
                for round_id in range(rounds):
                    shift = round_id % len(order)
                    for variant in order[shift:] + order[:shift]:
                        module, rpm = variants[variant]
                        # 消除上一轮 RPM 留下的启动延迟；不发请求，也不计入本轮。
                        with T.request_slot(0):
                            pass
                        root = Path(tmp) / name / str(round_id) / variant
                        jobs = workload(name, root)
                        observed = ObservedClient(client)
                        logs = []
                        downloader = module.Downloader(observed, rpm=rpm, log=logs.append)
                        print(f'START {name} round={round_id + 1} {variant} rpm={rpm}', flush=True)
                        start = time.monotonic()
                        stats = downloader.run(jobs, workers=2)
                        elapsed = time.monotonic() - start
                        trial = {'workload': name, 'round': round_id + 1, 'variant': variant,
                                 'wall_seconds': elapsed, 'stats': stats, 'calls': observed.calls,
                                 'peak_concurrency': observed.peak, 'outputs': [], 'logs': logs}
                        result['trials'].append(trial)
                        T._atomic_json(result, output)
                        if stats['fail'] or stats['cached'] or observed.peak != 1 or stats['requests'] != len(observed.calls):
                            raise AssertionError(f'无效对照：{name}/{variant}: {stats}')
                        for index, job in enumerate(jobs):
                            frame = canonical(pl.read_parquet(job.out), job.endpoint)
                            key = (name, index)
                            if key in references:
                                assert_frame_equal(frame, references[key], check_exact=True)
                            else:
                                references[key] = frame
                            trial['outputs'].append({'job': index, 'rows': frame.height, 'sha256': fingerprint(frame),
                                                     'bytes': job.out.stat().st_size})
                        trial['data_equal'] = True
                        cached = downloader.run(jobs, workers=2)
                        if cached['requests'] != 0:
                            raise AssertionError('重复运行没有命中本地缓存')
                        trial['cached_rerun_requests'] = cached['requests']
                        sdk = sum(c['seconds'] for c in observed.calls)
                        print(f'END {name} {variant} {elapsed:.3f}s sdk_calls={sdk:.3f}s rows={stats["rows"]} '
                              f'requests={stats["requests"]} peak={observed.peak}', flush=True)
                        result['summary'] = summarize(result['trials'])
                        T._atomic_json(result, output)
        result['status'] = 'complete'
        result['finished_utc'] = datetime.now(timezone.utc).isoformat()
    except BaseException as error:
        result['status'] = 'failed'
        result['error'] = f'{type(error).__name__}: {str(error)[:500]}'
        raise
    finally:
        T._atomic_json(result, output)
    print(json.dumps(result['summary'], indent=2), flush=True)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--workloads', nargs='+', choices=WORKLOADS, default=list(WORKLOADS))
    args = parser.parse_args(argv)
    run_benchmark(args.baseline, args.out, args.rounds, args.workloads)


if __name__ == '__main__':
    main()
