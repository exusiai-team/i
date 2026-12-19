"""只读清点 bucket：列一遍全部文件，按顶层目录、数据集汇总，并找出残留（不删任何东西）。

theta-recompress 手动派发（workflow_dispatch）时由分片 0 在开头跑一次，结果打进作业日志和 Step Summary。
残留分五类：
  superseded  EOD / OI / 1 分钟 OHLC 目录里，区间被同目录另一个文件完全盖住的旧文件（规则同 cloud.prune_superseded）；
  zstd3       _meta/zstd3 登记过、远端哈希仍等于登记值，即还没重压成 zstd 19 的文件；
  intent      只登记了意向、从没登记哈希的路径（上传与登记之间被取消）；
  parts       _parts 下的日分片（没写完的月份，中断续下用）；
  odd         不是 .parquet / .nodata / .json / .tsv / .txt 结尾，或带 .tmp / .z19 / .partial / .incomplete 的文件，以及 0 字节文件。
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run as R  # noqa: E402

sys.path.insert(0, str(R.IB2 / 'download'))
import hive  # noqa: E402

GB = 1024 ** 3
ODD_MARK = ('.tmp', '.z19', '.partial', '.incomplete')
OK_EXT = ('.parquet', '.nodata', '.json', '.tsv', '.txt', '.md', '.jsonl', '.csv')


def listing() -> list[tuple[str, int, str]]:
    """整个 bucket 递归列一遍：[(路径, 字节, xet_hash)]。"""
    items = R.api().list_bucket_tree(R.BUCKET, recursive=True)
    out = []
    for it in items:
        if getattr(it, 'type', 'file') != 'file':
            continue
        out.append((it.path, int(it.size or 0), getattr(it, 'xet_hash', '') or ''))
        if len(out) == 1:
            print(f'列表项字段：{ {k: str(v)[:40] for k, v in vars(it).items()} }', flush=True)
        m = getattr(it, 'mtime', None) or getattr(it, 'uploaded_at', None)
        if m is not None:
            MTIME[it.path] = str(m)[:16]
        u = getattr(it, 'uploaded_at', None)
        if u is not None:
            UPLOADED[it.path] = str(u)[:16]
    return out


MTIME: dict[str, str] = {}
UPLOADED: dict[str, str] = {}        # 服务器记的上传时间（mtime 是上传方本地文件的修改时间）


def superseded(files: dict[str, int]) -> list[str]:
    """extra/ 下 COMPACT 数据集里，被同目录另一个区间文件完全盖住的文件（相对 extra/ 的路径）。"""
    by_dir = defaultdict(list)
    for k in files:
        if k.split('/', 1)[0] in hive.COMPACT and '/' in k:
            d, n = k.rsplit('/', 1)
            s = hive.span(n)
            if s:
                by_dir[d].append((k, s))
    out = []
    for d, xs in by_dir.items():
        for k, t in xs:
            for k2, s in xs:
                if k2 != k and t[0] == s[0] and s[1] <= t[1] and t[2] <= s[2] and (t[1], t[2]) != (s[1], s[2]) \
                        and (t[3] or not s[3]):
                    out.append(k)
                    COVER[k] = k2
                    break
    return sorted(out)


COVER: dict[str, str] = {}


def classify(rows, reg: dict[str, str], intents: set[str]) -> dict:
    pre = R.REMOTE + '/'
    top = defaultdict(lambda: [0, 0])
    ds = defaultdict(lambda: [0, 0])
    extra, hashes = {}, {}
    odd = []
    for p, size, h in rows:
        head = p.split('/', 1)[0] if '/' in p else '(根目录)'
        top[head][0] += 1
        top[head][1] += size
        name = p.rsplit('/', 1)[-1]
        if size == 0 and not name.endswith('.nodata') or any(m in name for m in ODD_MARK) \
                or not name.endswith(OK_EXT):
            odd.append((p, size))
        if p.startswith(pre):
            k = p[len(pre):]
            extra[k], hashes[k] = size, h
            d = k.split('/', 1)[0]
            ds[d][0] += 1
            ds[d][1] += size
    sup = superseded(extra)
    z3 = sorted(k for k, h in reg.items() if k in hashes and hashes[k] == h)
    gone = sorted(k for k in reg if k not in hashes)
    parts = [(p, s) for p, s, _ in rows if p.startswith('_parts/')]
    return {'top': dict(top), 'ds': dict(ds), 'superseded': [(k, extra[k]) for k in sup],
            'zstd3': [(k, extra[k]) for k in z3], 'intent': sorted(i for i in intents if i in extra),
            'reg_gone': gone, 'parts': parts, 'odd': odd,
            'partial': [(p, s) for p, s, _ in rows if p.startswith('partial/')]}


def render(c: dict) -> str:
    def gb(n):
        return f'{n / GB:,.2f} GB'

    def tot(xs):
        return len(xs), sum(s for _, s in xs)

    lines = ['## bucket 清点（只读）', '', '### 顶层目录', '| 目录 | 文件数 | 大小 |', '|---|---:|---:|']
    for k, (n, s) in sorted(c['top'].items(), key=lambda kv: -kv[1][1]):
        lines.append(f'| {k} | {n:,} | {gb(s)} |')
    lines += ['', f'### {R.REMOTE}/ 各数据集', '| 数据集 | 文件数 | 大小 |', '|---|---:|---:|']
    for k, (n, s) in sorted(c['ds'].items(), key=lambda kv: -kv[1][1]):
        lines.append(f'| {k} | {n:,} | {gb(s)} |')
    lines += ['', '### 残留', '| 类别 | 文件数 | 大小 |', '|---|---:|---:|']
    for key, label in [('superseded', '被年文件盖住的旧区间文件'), ('zstd3', '还没重压成 zstd 19'),
                       ('parts', '_parts 日分片'), ('odd', '临时 / 半截 / 0 字节')]:
        n, s = tot(c[key])
        lines.append(f'| {label} | {n:,} | {gb(s)} |')
    lines.append(f'| 只登记意向、远端有文件 | {len(c["intent"]):,} | — |')
    lines.append(f'| 登记过、远端已没有 | {len(c["reg_gone"]):,} | — |')
    for key in ('superseded', 'zstd3', 'parts', 'odd'):
        if c[key]:
            lines += ['', f'{key} 举例：'] + [f'- {p} ({s:,} B)' for p, s in c[key][:8]]
            if key in ('superseded', 'zstd3', 'parts'):
                by = defaultdict(lambda: [0, 0])
                for p, s in c[key]:
                    d = p.split('/', 1)[0] if key != 'parts' else '/'.join(p.split('/')[:3])
                    by[d][0] += 1
                    by[d][1] += s
                lines.append(f'{key} 按目录：' + '；'.join(f'{d} {n} 个 {gb(s)}' for d, (n, s) in
                                                       sorted(by.items(), key=lambda kv: -kv[1][1])[:12]))
    sup = {k for k, _ in c['superseded']}
    if c['odd']:
        lines += ['', 'odd 全部（是否被同目录年文件盖住）：'] + [
            f'- {p} ({s:,} B, 上传 {MTIME.get(p, "?")}, {"被盖住" if p[len(R.REMOTE) + 1:] in sup else "没被盖住"})'
            for p, s in c['odd']]
    if c['superseded']:
        by = defaultdict(lambda: [0, 0])
        for k, s in c['superseded']:
            seg = k.split('/')
            yr = next((x for x in seg if x.startswith('year=')), '?')
            by[(seg[0], yr)][0] += 1
        lines.append('superseded 按数据集·年：' + '；'.join(f'{d} {y} {n} 个' for (d, y), (n, _) in sorted(by.items())))
        days = defaultdict(int)
        for k, _ in c['superseded']:
            days[MTIME.get(f'{R.REMOTE}/{k}', '?')[:10]] += 1
        cmp = defaultdict(int)
        for k, _ in c['superseded']:
            a, b = MTIME.get(f'{R.REMOTE}/{k}', ''), MTIME.get(f'{R.REMOTE}/{COVER.get(k, "")}', '')
            cmp['比盖住它的文件晚传' if a > b else '同一分钟' if a == b else '比盖住它的文件早传'] += 1
        lines.append('superseded 与盖住它的文件比上传时间：' + '；'.join(f'{x} {n} 个' for x, n in sorted(cmp.items())))
        for k, _ in c['superseded'][:3] + c['superseded'][-3:]:
            lines.append(f'  {k}（{MTIME.get(f"{R.REMOTE}/{k}", "?")}）← {COVER.get(k)}（{MTIME.get(f"{R.REMOTE}/{COVER.get(k, "")}", "?")}）')
        lines.append('superseded 按上传日期：' + '；'.join(f'{d} {n} 个' for d, n in sorted(days.items())))
    pd = defaultdict(lambda: [0, 0])
    for p, s in c.get('partial', []):
        pd['/'.join(p.split('/')[:4])][0] += 1
        pd['/'.join(p.split('/')[:4])][1] += s
    if pd:
        lines.append('partial 按段：' + '；'.join(f'{d} {n} 个 {gb(s)}' for d, (n, s) in sorted(pd.items())))
    if c['parts']:
        lines.append('parts 上传日期：' + '，'.join(sorted({MTIME.get(p, '?') for p, _ in c['parts']})))
    if c['intent']:
        lines += ['', 'intent 举例：'] + [f'- {p}' for p in c['intent'][:8]]
    return '\n'.join(lines)


def report(reg: dict[str, str], intents: set[str]) -> str:
    rows = listing()
    text = render(classify(rows, reg, intents))
    print(f'INVENTORY_BEGIN 共 {len(rows):,} 个文件\n{text}\nINVENTORY_END', flush=True)
    watch(rows)
    return text


WATCH = ('SPCX', 'ANT')          # 2026-12-19 用户问的两只 2026 年新股


SINCE = '2026-12-19 21:00'        # 「今天新增」从台北 12-20 05:00 起算（SPCX/ANT 与扩池 v2 开下之前）


def _ds(p: str) -> str:
    """路径 → 「顶层/数据集」：extra/<ds>、partial/2026-12/<规格>/<段>/<ds> 记成 partial:<ds>、_parts/<ds>。"""
    parts = p.split('/')
    if parts[0] == 'partial' and len(parts) > 4:
        return f'partial:{parts[4]}'
    return f'{parts[0]}:{parts[1]}' if len(parts) > 1 else parts[0]


def _sym(p: str) -> str | None:
    i = p.find('/underlying=')
    return p[i + 12:].split('/', 1)[0] if i >= 0 else None


def watch(rows) -> None:
    """WATCH 里的标的各数据集的文件数与大小；SINCE 以后新传的按数据集汇总；扩池 v2 新增标的各数据集已有多少只。"""
    import json
    for sym in WATCH:
        by = defaultdict(lambda: [0, 0])
        for p, n, _ in rows:
            if _sym(p) == sym:
                by[_ds(p)][0] += 1
                by[_ds(p)][1] += n
        print(f'WATCH {sym}：' + ('；'.join(f'{k} {c} 个 {b / 1e6:.1f} MB' for k, (c, b) in sorted(by.items())) or '无'),
              flush=True)
    new = defaultdict(lambda: [0, 0])
    for p, n, _ in rows:
        if UPLOADED.get(p, '') >= SINCE:
            new[_ds(p)][0] += 1
            new[_ds(p)][1] += n
    print(f'WATCH {SINCE} UTC 以后新传：' + ('；'.join(f'{k} {c} 个 {b / GB:.2f} GB' for k, (c, b) in sorted(new.items())) or '无'),
          flush=True)
    days = sorted((p.rsplit('_', 1)[1][:8], UPLOADED.get(p, '?')) for p, _, _ in rows
                  if p.startswith('_meta/pool/day_') and p.endswith('.json'))
    print(f'WATCH 扩池排名已做的抽样日 {len(days)} 个：' + '，'.join(f'{d}（{u[5:16]} 传）' for d, u in days), flush=True)
    try:
        dst = R.IB2 / 'temp' / 'watch_pool.json'
        R.fetch([('_meta/pool/pool.json', str(dst))])
        pool = json.loads(dst.read_text(encoding='utf-8'))
        names = set(pool['pool'])
        print(f'WATCH 扩池名单 {len(names)} 只（version {pool.get("version", 1)}，v1 {len(pool.get("v1") or [])} 只）；'
              + '，'.join(f'{s} {"在" if s in names else "不在"}' for s in WATCH) + f'；名单字段 {sorted(pool)[:8]}', flush=True)
        v1 = set(pool.get('v1') or [])
        old = defaultdict(lambda: [set(), 0, 0])
        for p, n, _ in rows:
            sy = _sym(p)
            if sy in v1 and p.startswith(R.REMOTE + '/'):
                c = old[_ds(p)]
                c[0].add(sy)
                c[1] += 1
                c[2] += n
        print(f'WATCH 原扩池 {len(v1)} 只已有数据：' + '；'.join(f'{k} {len(c[0])} 只 {c[1]} 个 {c[2] / GB:.2f} GB'
                                                     for k, c in sorted(old.items())), flush=True)
        added = names - set(pool.get('v1') or names)
        cov = defaultdict(lambda: [set(), 0, 0])
        for p, n, _ in rows:
            sy = _sym(p)
            if sy in added:
                c = cov[_ds(p)]
                c[0].add(sy)
                c[1] += 1
                c[2] += n
        print(f'WATCH 扩池新增 {len(added)} 只已有数据：' + ('；'.join(f'{k} {len(c[0])} 只 {c[1]} 个 {c[2] / GB:.2f} GB'
                                                         for k, c in sorted(cov.items())) or '还没有'), flush=True)
    except Exception as e:  # noqa: BLE001
        print(f'WATCH 读扩池名单失败：{type(e).__name__}: {str(e)[:160]}', flush=True)
