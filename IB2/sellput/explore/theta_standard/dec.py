"""B15 补 2026-12（issue #10，2026-12-17 用户定：订阅 12 月底停，等不到 12 月走完再按整月下）。
cloud.py 每轮走到占位批 B15 时起本脚本做子进程（占 ThetaData 会话）：把 12 月已经走完、还没下的日子按 manifest.dec_specs 的
全部规格下成月内短块（thetadl --partial --cache），一项规格下完就传 bucket、记一次进度，下一项接着下。
python -B IB2/sellput/explore/theta_standard/dec.py [--plan]      --plan 只列每项规格这次要下的日子，不联网 ThetaData

- 存放：bucket partial/2026-12/<规格>/<起MMDD>-<止MMDD>/<数据集>/...（hive 布局，与主数据同列）。月内短块与整月文件同名，
  所以单独放 partial/，不进 extra/，主数据的队列、补漏、重压缩都不碰它；读的时候把同一规格各段按日期接起来。
- 进度：本目录 dec.json（不入库；bucket _meta/partial/dec.json 是正本，cloud.py 每轮开跑先拉回）记每项规格下到哪天，
  through = 各项里最早的那个。12-31 下进来以后 manifest 不再排 B15。
- 某项失败（返回非 0）：这一项这一次的文件不传、进度不动，接着下后面的项，最后返回 1，下一轮从这一项重下。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402  （run 把 download/ 加进 sys.path，并带上 manifest、thetadl）

T, M = R.T, R.M
FIRST = date(2026, 12, 1)
LAST = date.fromisoformat(M.DEC_LAST)
WORK = R.IB2 / 'temp' / 'dec'
REMOTE = 'partial/2026-12'
META = '_meta/partial/dec.json'
ZSTD = '3'      # 两三周的量，不进重压缩；用快的级别省 CPU


def load(path: Path | None = None) -> dict:
    try:
        return json.loads((path or M.DEC_FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'specs': {}, 'runs': []}


def todo(state: dict, specs, through: date) -> list[tuple[str, list[str], date]]:
    """每项规格这次从哪天下起：上次下到的后一天（没下过是 12-01）；已经到 through 的不排。"""
    out = []
    for name, args in specs:
        done = state['specs'].get(name)
        start = date.fromisoformat(done) + timedelta(days=1) if done else FIRST
        if start <= through:
            out.append((name, args, start))
    return out


def window(args: list[str], start: date, end: date, cache: Path) -> list[str]:
    """把规格里的 --start / --end 换成这一次的日子，加 --partial、--cache 写单独的数据根。"""
    a = list(args)
    a[a.index('--start') + 1] = start.isoformat()
    a[a.index('--end') + 1] = end.isoformat()
    return [*a, '--partial', '--cache', str(cache), '--zstd-level', ZSTD]


def overall(state: dict, specs) -> str | None:
    got = [state['specs'].get(n) for n, _ in specs]
    return None if not got or None in got else min(got)


def save(state: dict) -> None:
    M.DEC_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8')
    R.hf(['uvx', 'hf', 'buckets', 'cp', str(M.DEC_FILE), f'hf://buckets/{R.BUCKET}/{META}'])


def summary_line(state: dict) -> str:
    t = state.get('through')
    return f'12 月已下到 {t}' if t else '12 月还没下完一轮'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--plan', action='store_true', help='只列每项规格这次要下的日子，不联网 ThetaData')
    a = ap.parse_args(argv)
    log = lambda s: print(s, flush=True)
    through = min(T.last_complete_day(), LAST)
    specs = M.dec_specs(M.load_pool())
    state = load()
    jobs = todo(state, specs, through)
    log(f'B15 补 12 月：{len(specs)} 项规格，最近完整交易日 {through}，这次要下 {len(jobs)} 项'
        + ''.join(f'\n  {n}：{s} → {through}' for n, _, s in jobs))
    if a.plan or not jobs:
        return 0
    failed = []
    for name, args, start in jobs:
        tag = f'{start:%m%d}-{through:%m%d}'
        cache = WORK / name / tag
        shutil.rmtree(WORK / name, ignore_errors=True)
        cache.mkdir(parents=True)
        log(f'B15 {name} {start} → {through}')
        rc = T.main(window(args, start, through, cache))
        if rc not in (0, None):
            failed.append(name)
            log(f'B15 {name} 失败（返回码 {rc}），这一项下一轮重下')
            continue
        R.hf(['uvx', 'hf', 'buckets', 'sync', str(cache), f'hf://buckets/{R.BUCKET}/{REMOTE}/{name}/{tag}'])
        state['specs'][name] = through.isoformat()
        state['through'] = overall(state, specs)
        state['runs'].append({'spec': name, 'start': start.isoformat(), 'through': through.isoformat(),
                              'at': datetime.now(timezone.utc).isoformat(timespec='seconds')})
        save(state)
        shutil.rmtree(WORK / name, ignore_errors=True)
    log(f'B15 结果：{summary_line(state)}' + (f'；失败 {len(failed)} 项：{" ".join(failed)}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
