"""Replay a settled DeepSeek delivery into parent-owned output paths."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from verify_core import HERE, OPT, ROOT, load, sha

LANES = {
    'gate': ('b2_gate_research', 'test_gate.py', 'run.py'),
    'ladder': ('b2_ladder_research', 'test_run.py', 'run.py'),
    'audit': ('b2_execution_audit', 'test_audit.py', 'audit.py'),
}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('lane', choices=LANES)
    args = ap.parse_args()
    lane = args.lane
    directory, test, run = LANES[lane]
    source = OPT / directory
    out = HERE / 'replays' / lane
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1', POLARS_MAX_THREADS='2')
    if env.get('PI_SCRATCH_DIR'):
        env.update(TMP=env['PI_SCRATCH_DIR'], TEMP=env['PI_SCRATCH_DIR'], TMPDIR=env['PI_SCRATCH_DIR'])
    result = dict(owner='parent_verifier', lane=lane, commands=[], verdict='running')
    commands = [('tests', [sys.executable, str(source / test)]),
                ('run', [sys.executable, str(source / run), '--out', str(out / 'audit.json' if lane == 'audit' else out)])]
    try:
        for kind, cmd in commands:
            start = time.monotonic()
            done = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=600)
            log = out / (kind + '.log')
            log.write_text(done.stdout + '\n' + done.stderr, encoding='utf-8')
            result['commands'].append(dict(kind=kind, argv=cmd, exit_code=done.returncode, seconds=round(time.monotonic()-start, 3), log=str(log.relative_to(ROOT))))
            print(lane, kind, 'exit=', done.returncode, 'log=', log.relative_to(ROOT), flush=True)
            if done.returncode:
                print((done.stdout + done.stderr)[-8000:])
                raise RuntimeError(f'{lane} {kind} failed')
        if lane != 'audit':
            origin = source / 'out' if lane == 'gate' else source
            a, b = load(origin / 'results.json'), load(out / 'results.json')
            assert a['results'] == b['results'], 'Metric results differ from delivered artifact'
            names = ('equity.csv', 'decisions.csv', 'definition_diff.csv') if lane == 'gate' else ('daily_equity.csv', 'coverage.csv', 'solutions.csv', 'stress.csv', 'integer_deviation.csv')
            equality = {n: sha(origin / n) == sha(out / n) for n in names}
            result['reproduced_csvs'] = equality
            assert all(equality.values()), equality
        else:
            a, b = load(source / 'audit.json'), load(out / 'audit.json')
            fields = ('b2_trade_set', 'counts', 'not_verifiable', 'fomc_readonly_check')
            equality = {k: a[k] == b[k] for k in fields}
            result['reproduced_sections'] = equality
            assert all(equality.values()), equality
            assert b['minute_quote_availability']['verdict'] == 'not_available_locally'
            assert b['minute_quote_availability']['iwm_spy_option_minute_files'] == 0
        result['verdict'] = 'replay_passed'
    except Exception as exc:
        result['verdict'] = 'failed'
        result['error'] = str(exc)
        raise
    finally:
        (out / 'replay_verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(lane, result['verdict'], flush=True)

if __name__ == '__main__':
    main()
