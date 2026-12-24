"""核对后删除被更宽规格盖住的旧规格文件（用户 2026-12-24 06:21 台北：「核对后删除」，答的是 32 GB、6,879 个旧规格文件那个问题）。

旧规格 = extra/ 同目录里另有一个同端点、更宽规格（dte 更大 / 不限、双边 ⊇ 单边、同时间窗同间隔）、日期区间盖住它的文件，
例如 quote_1m dte10 ⊂ dte45、eod / oi dte120 ⊂ dte3650（配对规则同 fullcheck.files_check）。
每个旧文件：拉下它和候选宽文件，宽文件只取旧文件日期区间内的行，按整行（全部列、计重复次数）看旧文件的每一行在宽文件里都有；
有一行找不到、列不一样、读不了，就不删、列出来。0 行的旧文件同样要求能读。
补漏清单（_meta/repair 的 remaining.json / gaps.json）里点到名的旧文件一个不删（补漏流程还在用）。
通过的每 200 个删一次（batch_bucket_files delete），删后 paths_info 再查。按 --shard / --shards 分片，时间到就停，下次接着做。
结果逐行打印，前缀 SUPER；每片结果另存 bucket _meta/supersede/<时间>_<片>.json。不碰 partial/、_meta/、_parts/。"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import zlib
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fullcheck as fc  # noqa: E402
import inventory as inv  # noqa: E402

R = inv.R
T = R.T
import polars as pl  # noqa: E402

WORK = R.IB2 / 'temp' / 'supersede'
BATCH = 200
LIMIT = 7000          # 用户同意的是 12-21 核查数出的 6,879 个；数出来多太多就只核不删


def say(s: str) -> None:
    print(f'SUPER {s}', flush=True)


def ymd(df: pl.DataFrame) -> pl.Expr:
    t, d = df.schema['date'], pl.col('date')
    if t.is_integer():
        if df.height == 0 or df['date'].min() > 10_000_000:
            return d.cast(pl.Int64)
        d = d.cast(pl.Date)
    elif t == pl.String:
        return d.str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64)
    return d.cast(pl.Date).dt.strftime('%Y%m%d').cast(pl.Int64)


def pairs(files: dict[str, int]) -> list[tuple[str, list[str], tuple]]:
    """[(旧文件, [候选宽文件...], 旧文件日期区间)]，路径相对 bucket。"""
    by_dir = defaultdict(list)
    for k in files:
        if k.startswith(f'{R.REMOTE}/') and k.endswith('.parquet'):
            by_dir[k.rsplit('/', 1)[0]].append(k)
    out = []
    for d, ks in by_dir.items():
        sym = fc._sym_of('/' + d + '/')
        if not sym:
            continue
        parsed = {k: T._parse_name(sym, k.rsplit('/', 1)[1][:-8]) for k in ks}
        for k, p in parsed.items():
            if not p:
                continue
            wide = [k2 for k2, p2 in parsed.items()
                    if k2 != k and p2 and T._norm(p2[1]) != T._norm(p[1]) and fc._wider(p2[0], p2[1], p[0], p[1])
                    and p2[2][0] <= p[2][0] and p[2][1] <= p2[2][1]]
            if wide:
                out.append((k, wide, p[2]))
    olds = {k for k, _, _ in out}
    # 先比本身不是旧规格的那个（最宽的），再比别的
    return [(k, sorted(w, key=lambda x: (x in olds, x)), s) for k, w, s in out]


def missing(old: pl.DataFrame, wide: pl.DataFrame) -> int | str:
    """旧文件里有多少行在宽文件里找不到（整行比、计重复次数）。列不一样或类型转不过去返回原因。"""
    if set(old.columns) != set(wide.columns):
        return f'列不同：旧多 {sorted(set(old.columns) - set(wide.columns))[:5]}，宽多 {sorted(set(wide.columns) - set(old.columns))[:5]}'
    try:
        old = old.select(wide.columns).cast(dict(wide.schema), strict=True)
    except Exception as e:  # noqa: BLE001
        return f'类型对不上：{type(e).__name__}'
    if old.height == 0:
        return 0
    have = wide.select(pl.struct(pl.all()).hash().alias('h'))['h'].value_counts()
    need = old.select(pl.struct(pl.all()).hash().alias('h'))['h'].value_counts()
    j = need.join(have, on='h', how='left', suffix='_w').fill_null(0)
    return int((j['count'] - j['count_w']).clip(lower_bound=0).sum())


KEYS = ('date', 'ms_of_day', 'expiration', 'strike', 'right')


def classify(old: pl.DataFrame, wide: pl.DataFrame) -> dict:
    """缺的行分三类：宽文件同一合约·时刻有、只是别的列值不同（数据修订）；宽文件根本没有这个合约·时刻且未到期（真缺）；
    已到期合约（expiration < date，持仓量第二天还会报一次）。真缺的按日期计数。"""
    old = old.select(wide.columns).cast(dict(wide.schema))
    miss = old.join(wide, on=old.columns, how='anti', nulls_equal=True)
    keys = [c for c in KEYS if c in wide.columns]
    absent = miss.join(wide.select(keys).unique(), on=keys, how='anti', nulls_equal=True)
    expired = absent.filter(pl.col('expiration').cast(pl.Int64) < pl.col('date').cast(pl.Int64)) \
        if {'expiration', 'date'} <= set(absent.columns) and absent.height else absent.head(0)
    real = absent.join(expired, on=absent.columns, how='anti', nulls_equal=True) if expired.height else absent
    days = {int(k): n for k, n in real.group_by('date').len().iter_rows()} if real.height and 'date' in real.columns else {}
    return {'missing': miss.height, 'revised': miss.height - absent.height, 'expired': expired.height, 'absent': real.height,
            'days': days}


def protected() -> set[str]:
    """补漏清单里点到名的文件名（只比文件名，宁可多护）。"""
    names = set()
    WORK.mkdir(parents=True, exist_ok=True)
    for rel in ('_meta/repair/remaining.json', '_meta/repair/gaps.json'):
        p = WORK / rel.replace('/', '_')
        try:
            R.api().download_bucket_files(R.BUCKET, [(rel, str(p))])
            text = p.read_text(encoding='utf-8')
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f'补漏清单 {rel} 读不到（{type(e).__name__}），这次一个都不删') from e
        for tok in text.replace('"', ' ').replace('\\', '/').split():
            if tok.endswith('.parquet'):
                names.add(tok.rsplit('/', 1)[-1].rstrip(',]}'))
    return names


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--shard', type=int, default=0)
    ap.add_argument('--shards', type=int, default=1)
    ap.add_argument('--budget-min', type=float, default=240)
    ap.add_argument('--dry-run', action='store_true', help='只核对不删')
    ap.add_argument('--classify', action='store_true', help='只核不删，没通过的把缺的行分类（修订 / 已到期 / 真缺）')
    a = ap.parse_args(argv)
    if a.classify:
        a.dry_run = True
    deadline = time.time() + a.budget_min * 60
    api = R.api()
    rows = inv.listing()
    files = {p: n for p, n, _ in rows}
    keep = protected()
    allp = pairs(files)
    if len(allp) > LIMIT and not a.dry_run:
        say(f'旧规格 {len(allp)} 个，比用户同意的 6,879 个多出太多（上限 {LIMIT}），这次只核不删')
        a.dry_run = True
    mine = [x for x in allp if zlib.crc32(x[0].encode()) % a.shards == a.shard]
    skip = [x for x in mine if x[0].rsplit('/', 1)[1] in keep]
    todo = sorted((x for x in mine if x[0].rsplit('/', 1)[1] not in keep), key=lambda x: (x[1][0], x[0]))
    say(f'片 {a.shard}/{a.shards}：全部旧规格 {len(allp)} 个 {sum(files[x[0]] for x in allp) / 1e9:.2f} GB；'
        f'本片 {len(mine)} 个，补漏清单点名不删 {len(skip)} 个，待核 {len(todo)} 个 {sum(files[x[0]] for x in todo) / 1e9:.2f} GB')
    shutil.rmtree(WORK / 'f', ignore_errors=True)
    (WORK / 'f').mkdir(parents=True)
    cache: dict[str, pl.DataFrame] = {}
    ok, bad, gone, freed = [], [], 0, 0
    cls: list[dict] = []
    kinds = Counter()

    def flush():
        nonlocal gone, freed
        if not ok or a.dry_run:
            return
        go = [p for p, _ in ok]
        api.batch_bucket_files(R.BUCKET, delete=go)
        left = R.paths_info(go)
        gone += len(go) - len(left)
        freed += sum(n for p, n in ok if p not in left)
        say(f'删 {len(go)} 个，删后再查仍在 {len(left)} 个；本片累计删 {gone} 个 {freed / 1e9:.2f} GB')
        for p in sorted(left)[:10]:
            say(f'仍在 {p}')
        ok.clear()

    n = 0
    for old, wides, span in todo:
        if time.time() > deadline:
            say(f'时间到，本片还剩 {len(todo) - n} 个没核')
            break
        n += 1
        try:
            po = WORK / 'f' / 'old.parquet'
            api.download_bucket_files(R.BUCKET, [(old, str(po))], raise_on_missing_files=True)
            dfo = pl.read_parquet(po)
            lo, hi = int(f'{span[0]:%Y%m%d}'), int(f'{span[1]:%Y%m%d}')
            verdict = None
            for w in wides:
                if w not in cache:
                    cache.clear()
                    pw = WORK / 'f' / 'wide.parquet'
                    api.download_bucket_files(R.BUCKET, [(w, str(pw))], raise_on_missing_files=True)
                    cache[w] = pl.read_parquet(pw)
                    pw.unlink()
                dw = cache[w]
                dw = dw.filter(ymd(dw).is_between(lo, hi)) if 'date' in dw.columns and dw.height else dw
                m = missing(dfo, dw)
                if m == 0:
                    verdict = None
                    break
                verdict = f'{w.rsplit("/", 1)[1]}：{m if isinstance(m, str) else f"缺 {m} 行（旧 {dfo.height} 行）"}'
                if a.classify and not isinstance(m, str):
                    c = classify(dfo, dw)
                    cls.append({'old': old, 'wide': w, **c})
                    say(f'分类 {old}：修订 {c["revised"]}，已到期 {c["expired"]}，真缺 {c["absent"]}'
                        + (f'（{" ".join(f"{k}:{v}" for k, v in sorted(c["days"].items())[:8])}）' if c['days'] else ''))
                    break
            po.unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001
            verdict = f'读不了：{type(e).__name__}: {str(e)[:120]}'
        spec = old.rsplit('/', 1)[1].split('_', 1)[1].rsplit('_', 1)[0]
        if verdict is None:
            ok.append((old, files[old]))
            kinds[spec] += 1
            if len(ok) >= BATCH:
                flush()
        else:
            bad.append((old, verdict))
            say(f'不通过 {old}：{verdict}')
        if n % 100 == 0:
            say(f'进度 {n}/{len(todo)}，通过待删 {len(ok)}，不通过 {len(bad)}')
    flush()
    say(f'片 {a.shard} 完：核了 {n} 个，删 {gone} 个 {freed / 1e9:.2f} GB，不通过 {len(bad)} 个，补漏清单点名留着 {len(skip)} 个'
        + ('（只核不删）' if a.dry_run else ''))
    say('通过的规格分布：' + '；'.join(f'{k} {v}' for k, v in kinds.most_common(12)))
    rec = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'shard': a.shard, 'checked': n, 'deleted': gone,
           'freed_bytes': freed, 'bad': bad, 'protected': [x[0] for x in skip], 'dry_run': a.dry_run, 'classify': cls}
    if a.classify:
        real = [c for c in cls if c['absent']]
        say(f'分类汇总：{len(cls)} 个；只有修订 / 已到期的 {len(cls) - len(real)} 个；宽文件真缺数据的 {len(real)} 个，'
            f'共 {sum(c["absent"] for c in real)} 行、{len({(c["wide"], d) for c in real for d in c["days"]})} 个文件·日')
        for c in real:
            say(f'真缺 {c["wide"]}：' + ' '.join(f'{k}:{v}' for k, v in sorted(c['days'].items())))
    p = WORK / 'result.json'
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding='utf-8')
    try:
        R.upload([(p, f'_meta/supersede/{rec["at"][:16].replace(":", "")}_{a.shard}.json')])
    except Exception as e:  # noqa: BLE001
        say(f'结果没存上 bucket：{e}')
    return 0


if __name__ == '__main__':      # 单独进程跑（hf_xet 线程不能留在重压进程里）
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f'SUPER 出错：{type(e).__name__}: {str(e)[:300]}', flush=True)
