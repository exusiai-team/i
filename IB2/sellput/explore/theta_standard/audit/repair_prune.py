"""从补漏重试清单（_meta/repair/remaining.json）拿掉确实补不了、或已经不用补的条目（2026-12-21 全面核查后）。
只改这份清单，不动任何数据文件；拿掉的条目连同原因另存 _meta/repair/removed_2026-12-21.json，要恢复照着加回去即可。
条目在 repair_prune.json：{file: 目标文件名, day, why}。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import repair  # noqa: E402


def run() -> None:
    drop = {(x['file'], x['day']): x['why'] for x in json.loads((HERE / 'repair_prune.json').read_text(encoding='utf-8'))}
    api = repair.R.api()
    state = repair.load_state(api, log=lambda s: print(s, flush=True))
    keep, gone = [], []
    for t in state:
        key = (t['rel'].rsplit('/', 1)[1], t['days'][0])
        (gone if key in drop else keep).append({**t, 'why_removed': drop[key]} if key in drop else t)
    print(f'PRUNE 清单 {len(state)} 条，拿掉 {len(gone)} 条（名单里 {len(drop)} 条），留下 {len(keep)} 条', flush=True)
    for t in gone:
        print(f"PRUNE 拿掉 {t['rel']} {t['days'][0]}：{t['why_removed']}", flush=True)
    if not gone:
        return
    p = repair.WORK / 'removed_2026-12-21.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(gone, ensure_ascii=False, indent=1), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(p), '_meta/repair/removed_2026-12-21.json')])
    repair.save_state(api, [t for t in repair.load_state(api, log=lambda s: None)
                            if (t['rel'].rsplit('/', 1)[1], t['days'][0]) not in drop])
    after = repair.load_state(api, log=lambda s: None)
    print(f'PRUNE 写回后清单 {len(after)} 条', flush=True)


if __name__ == '__main__':
    run()
