"""只读全面核查（2026-12-21 用户：「核查所有一切的东西，把所有问题都搞清楚」）。不删、不改 bucket 上任何文件。

1. 补漏清单（_meta/repair/remaining.json 整天缺失、gaps.json 部分缺失）逐条：目标文件当天现在有没有行（缺口还在不在）；
   同目录有没有更宽规格的文件（dte 更大 / 不限到期日 / 时间窗更宽 / 年区间），那里当天有没有数据。
   有的话，这个缺口对研究没有影响（用宽规格那份就有），重试旧规格是空转。
2. 计划对照：manifest 全部批（含扩池名单）逐块看远端：有数据 / 无数据标记 / 缺；无数据标记里，同标的同月别的数据集有数据的记为可疑。
3. 文件：0 字节、过小的 parquet；盘中月文件比同标的同规格相邻月份小得多的（可能没下全）；被宽规格完全盖住的旧规格文件（量与 GB）。
4. 12 月补：_meta/partial/dec.json 的进度与 partial/ 下各规格文件数。
结果逐行打印，前缀 FULL。"""
from __future__ import annotations

import importlib
import json
import re
import shutil
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inventory as inv  # noqa: E402

R = inv.R
T = R.T
WORK = R.IB2 / 'temp' / 'fullcheck'
DEADLINE = time.time() + 150 * 60


def say(s: str) -> None:
    print(f'FULL {s}', flush=True)


def _ymd_expr(df):
    import polars as pl
    t, d = df.schema['date'], pl.col('date')
    if t.is_integer():
        return d.cast(pl.Int64) if df.height == 0 or df['date'].min() > 10_000_000 else d.cast(pl.Date).dt.strftime('%Y%m%d').cast(pl.Int64)
    if t == pl.String:
        return d.str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64)
    return d.dt.strftime('%Y%m%d').cast(pl.Int64)


def _day_rows(path: Path, day: date, contract: dict | None = None) -> int | str:
    """文件里某天（可选某合约）的行数；读不出返回原因。"""
    import polars as pl
    try:
        cols = pl.read_parquet_schema(path)
        need = ['date'] + [c for c in ('expiration', 'strike', 'right') if c in cols]
        df = pl.read_parquet(path, columns=need)
        df = df.filter(_ymd_expr(df) == int(f'{day:%Y%m%d}'))
        if contract and 'expiration' in df.columns:
            e = int(re.sub(r'\D', '', str(contract['expiration']))[:8])
            ex = df.schema['expiration']
            ecol = pl.col('expiration').cast(pl.Int64) if ex.is_integer() else pl.col('expiration').cast(pl.String).str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64)
            df = df.filter(ecol == e)
            if 'strike' in df.columns:
                k = float(contract['strike'])
                df = df.filter(((pl.col('strike').cast(pl.Float64) - k).abs() < 1e-6) |
                               ((pl.col('strike').cast(pl.Float64) - k * 1000).abs() < 1e-3))
            if 'right' in df.columns and contract.get('right'):
                r0 = str(contract['right']).upper()[:1]
                df = df.filter(pl.col('right').cast(pl.String).str.to_uppercase().str.slice(0, 1) == r0)
        return df.height
    except Exception as e:  # noqa: BLE001
        return f'读不出 {type(e).__name__}: {str(e)[:80]}'


def _sym_of(rel: str) -> str | None:
    m = re.search(r'/underlying=([^/]+)/', rel)
    return m.group(1) if m else None


def _wider(endpoint, params, tp, tparams) -> bool:
    """params 这份是不是 tparams 的同端点更宽规格（不要求完全不同；调用方排除同一文件）。"""
    if endpoint != tp:
        return False
    for k in ('time', 'interval', 'band', 'nexp', 'strike_range'):
        if params.get(k) != tparams.get(k):
            return False
    if 'start' in tparams and not (params.get('start', '0000') <= tparams['start'] and tparams.get('end', '9999') <= params.get('end', '0000')):
        return False
    if not (T._rights(tp, tparams) <= T._rights(endpoint, params)):
        return False
    want, have = tparams.get('max_dte'), params.get('max_dte')
    return have is None or (want is not None and want <= have)


def gaps(files: dict[str, int]) -> None:
    import repair
    WORK.mkdir(parents=True, exist_ok=True)
    state = repair.load_state(R.api(), log=lambda s: None)
    p = WORK / 'gaps.json'
    R.fetch([(repair.GAPS_STATE, str(p))])
    partial = json.loads(p.read_text(encoding='utf-8')) if p.exists() else []
    say(f'补漏清单：整天 {len(state)} 条，部分 {len(partial)} 条')
    items = [('整天', t['rel'], date.fromisoformat(str(t['date'])[:10]), None) for t in state for _ in [0]
             if 'rel' in t and 'date' in t]
    if len(items) != len(state):
        say(f'整天清单字段：{sorted(state[0]) if state else []}')
        items = []
        for t in state:
            rel = t.get('rel') or t.get('path') or t.get('file')
            for d in (t.get('days') or [t.get('date') or t.get('day')]):
                if rel and d:
                    items.append(('整天', rel, date.fromisoformat(str(d)[:10]), None))
    for g in partial:
        items.append(('部分', g['rel'], date.fromisoformat(str(g['date'])[:10]),
                      {'expiration': g.get('expiration'), 'strike': g.get('strike'), 'right': g.get('right')}))
    say(f'展开成 {len(items)} 条（文件 × 天 × 合约）')
    by_dir = defaultdict(list)
    for k in files:
        by_dir[k.rsplit('/', 1)[0]].append(k)
    out = Counter()
    rows = []
    groups = defaultdict(list)
    for kind, rel, day, con in items:
        groups[rel].append((kind, day, con))
    for rel, its in sorted(groups.items()):
        if time.time() > DEADLINE:
            say(f'补漏核查超时，剩下 {len(groups)} 个文件没看')
            break
        sym = _sym_of(rel)
        d0 = rel.rsplit('/', 1)[0]
        stem = rel.rsplit('/', 1)[1].rsplit('.', 1)[0]
        tp = T._parse_name(sym, stem) if sym else None
        # 同目录或年目录（月文件并进年区间）里的候选：目标本身（或盖住它的同规格年文件）+ 更宽规格
        dirs = {d0, re.sub(r'/month=\d+$', '', d0)}
        cands = []
        for d in dirs:
            for k in by_dir.get(d, []):
                if not k.endswith('.parquet'):
                    continue
                cp = T._parse_name(sym, k.rsplit('/', 1)[1][:-8])
                if not cp or not tp:
                    continue
                same = cp[0] == tp[0] and T._norm(cp[1]) == T._norm(tp[1])
                if (same or _wider(cp[0], cp[1], tp[0], tp[1])) and any(cp[2][0] <= day <= cp[2][1] for _, day, _ in its):
                    cands.append((k, 'same' if same else 'wider'))
        local = {}
        if cands:
            pairs = [(f'{R.REMOTE}/{k}', str(WORK / 'g' / k)) for k, _ in cands]
            try:
                R.fetch(pairs)
            except Exception as e:  # noqa: BLE001
                say(f'拉不下 {rel} 的候选：{type(e).__name__}: {str(e)[:100]}')
            for k, how in cands:
                f = WORK / 'g' / k
                if f.exists():
                    local[k] = (f, how)
        for kind, day, con in its:
            same_rows = [(k, _day_rows(f, day, con)) for k, (f, how) in local.items() if how == 'same']
            wide_rows = [(k, _day_rows(f, day, con)) for k, (f, how) in local.items() if how == 'wider']
            still = all(isinstance(n, int) and n == 0 for _, n in same_rows) if same_rows else None
            wide_ok = [k.rsplit('/', 1)[1] for k, n in wide_rows if isinstance(n, int) and n > 0]
            if still is False:
                verdict = '已经补上（文件里这天现在有数据）'
            elif wide_ok:
                verdict = '更宽规格的文件里有这天'
            elif still is None:
                verdict = '目标文件和同规格年文件都不在远端'
            else:
                verdict = '仍缺，更宽规格里也没有'
            out[(kind, verdict)] += 1
            rows.append({'kind': kind, 'rel': rel, 'day': day.isoformat(), 'contract': con, 'verdict': verdict,
                         'same': [(k.rsplit('/', 1)[1], n) for k, n in same_rows],
                         'wider': [(k.rsplit('/', 1)[1], n) for k, n in wide_rows]})
        shutil.rmtree(WORK / 'g', ignore_errors=True)
    for (kind, v), n in sorted(out.items()):
        say(f'补漏归类 {kind}：{v} {n} 条')
    for r in rows:
        print('FULLGAP ' + json.dumps(r, ensure_ascii=False, default=str), flush=True)


def plan_vs_remote(files: dict[str, int]) -> None:
    """manifest 全部 thetadl 批逐块对照远端（扩池名单先从 bucket 拉回再展开）。"""
    try:
        R.fetch([('_meta/pool/pool.json', str(R.M.POOL_FILE))])
        importlib.reload(R.M)
    except Exception as e:  # noqa: BLE001
        say(f'拉扩池名单失败：{type(e).__name__}: {str(e)[:100]}')
    M = R.M
    rels = [k for k in files]
    by_dir = T.index_dirs(rels)
    tot = Counter()
    sus = []
    nod_by = Counter()
    data_months = defaultdict(set)      # (sym, yyyymm) → 有数据的数据集
    for k in rels:
        if k.endswith('.parquet') and files[k] > 0:
            sym = _sym_of('/' + k)
            m = re.search(r'_(\d{6})(?:-(\d{6}))?\.parquet$', k)
            if sym and m:
                a, b = int(m.group(1)), int(m.group(2) or m.group(1))
                y, mo = divmod(a, 100)
                while y * 100 + mo <= b:
                    data_months[(sym, y * 100 + mo)].add(k.split('/', 1)[0])
                    mo += 1
                    if mo > 12:
                        y, mo = y + 1, 1
    for name, tier, args in M.BATCHES:
        if M.is_script(args):
            continue
        jobs, _, err = R.plan(args)
        if err:
            say(f'计划 {name} 参数错误：{err}')
            continue
        c = Counter()
        for j in jobs:
            rel = j.path.relative_to(R.ROOT).as_posix()
            d = rel.rpartition('/')[0]
            got = None
            for nm in by_dir.get(d, ()):
                for ext in ('.parquet', '.nodata'):
                    if nm.endswith(ext):
                        parsed = T._parse_name(j.sym, nm[:-len(ext)])
                        if parsed and parsed[2][0] <= j.a and j.b <= parsed[2][1] and T._superset(parsed[0], parsed[1], j):
                            if ext == '.parquet':
                                got = 'data'
                            elif got is None:
                                got = 'nodata'
                        break
            c[got or 'missing'] += 1
            if got == 'nodata':
                ym = j.a.year * 100 + j.a.month
                others = data_months.get((j.sym, ym), set()) - {rel.split('/', 1)[0]}
                nod_by[(tier, rel.split('/', 1)[0])] += 1
                if others:
                    sus.append((name, rel.rsplit('/', 1)[1], sorted(others)))
            elif got is None:
                sus.append((name, rel.rsplit('/', 1)[1], ['缺：远端没有这块']))
        tot += c
        say(f'计划 {name}：{len(jobs)} 块，有数据 {c["data"]}，无数据标记 {c["nodata"]}，缺 {c["missing"]}')
    say(f'计划合计：有数据 {tot["data"]}，无数据标记 {tot["nodata"]}，缺 {tot["missing"]}')
    for (tier, ds), n in sorted(nod_by.items()):
        say(f'无数据标记 {tier} {ds}：{n}')
    say(f'可疑（无数据标记但同标的同月别的数据集有数据，或缺）：{len(sus)} 块')
    for x in sus[:400]:
        print('FULLSUS ' + json.dumps(x, ensure_ascii=False), flush=True)


INTRA = ('option_quote_1m', 'option_quoteb_1s', 'option_trade_quote', 'option_greeks1_1m')


def files_check(files: dict[str, int]) -> None:
    zero = Counter()
    tiny = Counter()
    for k, n in files.items():
        if k.endswith('.parquet'):
            ds = k.split('/', 1)[0]
            if n == 0:
                zero[ds] += 1
            elif n < 1024:
                tiny[ds] += 1
    say(f'0 字节 parquet：{dict(zero) or "无"}；小于 1 KB：{dict(tiny) or "无"}')
    # 盘中月文件：同标的同规格，比前后各 6 个月中位数的 15% 还小（中位数 > 2 MB）
    groups = defaultdict(list)
    for k, n in files.items():
        if k.split('/', 1)[0] in INTRA and k.endswith('.parquet'):
            m = re.match(r'(.*)_(\d{6})\.parquet$', k.rsplit('/', 1)[1])
            if m:
                groups[(k.split('/', 1)[0], m.group(1))].append((int(m.group(2)), n, k))
    low = []
    for g, xs in groups.items():
        xs.sort()
        for i, (ym, n, k) in enumerate(xs):
            nb = [x[1] for x in xs[max(0, i - 6):i] + xs[i + 1:i + 7]]
            if len(nb) >= 4:
                med = statistics.median(nb)
                if med > 2e6 and n < 0.15 * med:
                    low.append((n / med, k, n, med))
    low.sort()
    say(f'盘中月文件比相邻月份小很多（<15% 中位数）：{len(low)} 个')
    for r, k, n, med in low[:80]:
        print(f'FULLSMALL {k} {n / 1e6:.2f} MB，相邻中位数 {med / 1e6:.1f} MB（{r:.0%}）', flush=True)
    # 旧规格：同目录有更宽规格文件完全盖住它
    by_dir = defaultdict(list)
    for k in files:
        if k.endswith('.parquet'):
            by_dir[k.rsplit('/', 1)[0]].append(k)
    old = Counter()
    oldb = Counter()
    ex = defaultdict(list)
    for d, ks in by_dir.items():
        sym = _sym_of('/' + d + '/')
        if not sym:
            continue
        parsed = {k: T._parse_name(sym, k.rsplit('/', 1)[1][:-8]) for k in ks}
        for k, p in parsed.items():
            if not p:
                continue
            for k2, p2 in parsed.items():
                if k2 == k or not p2:
                    continue
                if (T._norm(p2[1]) != T._norm(p[1]) and _wider(p2[0], p2[1], p[0], p[1])
                        and p2[2][0] <= p[2][0] and p[2][1] <= p2[2][1]):
                    spec = re.sub(r'_\d{6}(-\d{6})?$', '', k.rsplit('/', 1)[1][:-8]).replace(sym + '_', '', 1)
                    wspec = re.sub(r'_\d{6}(-\d{6})?$', '', k2.rsplit('/', 1)[1][:-8]).replace(sym + '_', '', 1)
                    key = (d.split('/', 1)[0], spec, wspec)
                    old[key] += 1
                    oldb[key] += files[k]
                    if len(ex[key]) < 3:
                        ex[key].append(k)
                    break
    say(f'被更宽规格完全盖住的旧规格文件：{sum(old.values())} 个 {sum(oldb.values()) / 1e9:.2f} GB')
    for key, n in sorted(old.items(), key=lambda x: -oldb[x[0]]):
        say(f'旧规格 {key[0]} {key[1]} ⊂ {key[2]}：{n} 个 {oldb[key] / 1e9:.2f} GB，例 {ex[key][0]}')


def dec_check(rows) -> None:
    p = WORK / 'dec.json'
    try:
        R.fetch([('_meta/partial/dec.json', str(p))])
        st = json.loads(p.read_text(encoding='utf-8'))
        say(f"12 月补：through {st.get('through')}，ended {st.get('ended')}，各规格 {st.get('specs')}")
    except Exception as e:  # noqa: BLE001
        say(f'12 月补进度读不出：{type(e).__name__}: {str(e)[:100]}')
    c = Counter()
    for path, n, _ in rows:
        if path.startswith('partial/2026-12/'):
            parts = path.split('/')
            c[(parts[2], parts[3])] += 1
    for (spec, seg), n in sorted(c.items()):
        say(f'12 月补文件 {spec} {seg}：{n} 个')


def run() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    rows = inv.listing()
    files = {p[len(R.REMOTE) + 1:]: n for p, n, _ in rows if p.startswith(R.REMOTE + '/')}
    say(f'远端 extra/ {len(files)} 个文件')
    for step in (lambda: dec_check(rows), lambda: files_check(files), lambda: plan_vs_remote(files), lambda: gaps(files)):
        try:
            step()
        except Exception as e:  # noqa: BLE001
            import traceback
            say(f'这一步出错：{type(e).__name__}: {str(e)[:200]}')
            traceback.print_exc()
    shutil.rmtree(WORK, ignore_errors=True)


if __name__ == '__main__':
    run()
