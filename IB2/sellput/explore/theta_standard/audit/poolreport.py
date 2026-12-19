"""只读：扩池名单 v2 的逐只明细（2026-12-19 用户要新增标的清单与必要性）。
拉回 bucket _meta/pool/（pool.json 与各抽样日成交额），对名单里每只算：最好名次与那天、那天的 dte≤45 期权成交额、
22 个抽样日里进前 1000 的次数与年份数、各抽样日成交额合计、最近抽样日（2026-12-09）的成交额与名次。
CSV 打在 POOLREPORT_BEGIN / POOLREPORT_END 之间；另打 79 只、原扩池、新增三组的成交额合计做对比。"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run as R  # noqa: E402

M = R.M
WORK = R.IB2 / 'temp' / 'poolreport'


def run() -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    R.hf(['uvx', 'hf', 'buckets', 'sync', f'hf://buckets/{R.BUCKET}/_meta/pool', str(WORK)])
    pool = json.loads((WORK / 'pool.json').read_text(encoding='utf-8'))
    top = pool['top']
    days = {}
    for f in sorted(WORK.glob('day_*.json')):
        d = json.loads(f.read_text(encoding='utf-8'))
        if d['date'] in pool['days']:
            days[d['date']] = d['premium']
    ranks = {d: {s: i for i, s in enumerate(sorted(v, key=lambda s: (-v[s], s)))} for d, v in days.items()}
    last = max(days)
    v1, names = set(pool.get('v1') or []), pool['pool']
    rows = []
    for s in names:
        hit = [(ranks[d][s], d) for d in days if s in ranks[d] and ranks[d][s] < top]
        best = min(hit) if hit else (None, None)
        total = sum(days[d].get(s, 0.0) for d in days)
        rows.append((s, 'v1' if s in v1 else 'new', best[0] + 1 if best[0] is not None else '', best[1] or '',
                     round(days[best[1]].get(s, 0.0)) if best[1] else 0, len(hit), len({d[:4] for _, d in hit}),
                     round(total), round(days[last].get(s, 0.0)), ranks[last].get(s, -1) + 1 or ''))
    print('POOLREPORT_BEGIN', flush=True)
    print('symbol,group,best_rank,best_day,premium_best_day_usd,days_in_top,years_in_top,premium_sum_all_days_usd,'
          f'premium_{last}_usd,rank_{last}', flush=True)
    for r in rows:
        print(','.join(str(x) for x in r), flush=True)
    print('POOLREPORT_END', flush=True)
    keep = sorted({s for d in days for s, r in ranks[d].items() if r < 2000})     # 任一抽样日进过前 2000
    ds = sorted(days)
    print('RANKS_BEGIN', flush=True)
    print('symbol,' + ','.join(f'r{d},p{d}' for d in ds), flush=True)
    for s in keep:
        print(s + ',' + ','.join(f"{ranks[d][s] + 1 if s in ranks[d] else ''},{round(days[d].get(s, 0.0))}" for d in ds),
              flush=True)
    print('RANKS_END', flush=True)
    grp = {'ALL79': set(M.ALL79), 'IPO26': set(M.IPO26), 'v1': v1, 'new': set(names) - v1}
    for d in sorted(days):
        tot = sum(days[d].values())
        print(f'POOLSUM {d} 全部 {tot:.0f} 代码 {len(days[d])} ' + ' '.join(
            f'{g} {sum(days[d].get(s, 0.0) for s in ss):.0f}' for g, ss in grp.items()), flush=True)


if __name__ == '__main__':
    run()
