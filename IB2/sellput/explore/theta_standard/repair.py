"""补回 bucket 盘中月文件里整天缺失的交易日（2026-12-03 全景核查：2022-10-21、2024-06-21 共 62 个文件各缺一天，
同日 EOD 有数据，是服务端当时回了 "No data found"、thetadl 当成无数据日跳过）。不改 thetadl：
  1. 从 bucket 拉回月文件（与 .gaps.json），按 date 拆回日分片放进该块的 .parts（月文件本就是日分片按日期原样串接）；
  2. thetadl.Downloader.run_job 只会去下没有分片的日子（缺的那天，加上月内休市日——回无数据、不落行），再原样拼回月文件；
  3. 核对：原有各天逐行逐值相同（含行序），缺的天现在有行；都满足才覆盖上传 bucket（batch_bucket_files），再核对远端大小。
仍拿不到的天不动远端文件，记"仍缺"。结果写 stdout，并上传 bucket _meta/repair/<时间>.json 供本机读取。
入口：cloud.py --only REPAIR（Actions：gh workflow run theta-queue.yml -f only=REPAIR；only 非空时不派下一轮）。
离线自测：python repair.py --plan（只列目标，不联网 ThetaData）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402  （run 把 download/ 加进 sys.path，并带上 thetadl）

T = R.T
TARGETS = HERE / 'repair_targets.json'
WORK = R.IB2 / 'temp' / 'repair'
BUCKET = R.BUCKET


def ymd(v: int) -> date:
    return date(v // 10000, v // 100 % 100, v % 100)


def split_parts(src: Path, job) -> list[date]:
    """原月文件按 date 拆成日分片（行序不变），写进 job.partdir；返回原有的日子。"""
    import polars as pl
    df = pl.read_parquet(src)
    job.partdir.mkdir(parents=True, exist_ok=True)
    days = []
    for (v,), g in df.group_by('date', maintain_order=True):
        d = ymd(v)
        T._atomic_parquet(g, job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet', T.PART)
        days.append(d)
    return days


def same_days(old: Path, new: Path, days: list[date]) -> bool:
    """新文件里原有那些天的行与原文件逐行逐值相同（含行序）。"""
    import polars as pl
    ints = [d.year * 10000 + d.month * 100 + d.day for d in days]
    a = pl.read_parquet(old)
    b = pl.read_parquet(new).filter(pl.col('date').is_in(ints))
    return a.equals(b, null_equal=True)


def repair_one(api, client, t: dict, log, pre: dict | None = None) -> dict:
    """pre：{日: 已拿到的当天原始响应}——服务端对缺日时有时无（2026-12-03 IWM 2024-06-21 探测有、紧接着再请求又无），
    已拿到的直接落成日分片，run_job 不再为它发请求。"""
    rel, want = t['rel'], [date.fromisoformat(x) for x in t['days']]
    sym = rel.split('/')[1].split('=', 1)[1]
    name = rel.rsplit('/', 1)[1]
    ep, params, (a, b) = T._parse_name(sym, name[:-len('.parquet')])
    root = WORK / 'extra'
    job = T.job_at(ep, sym, a, b, dict(params), root)       # 不经 plan_series：它按订阅档起点裁月份
    if job.out.name != name:
        raise RuntimeError(f'重建的块名 {job.out.name} ≠ {name}')
    shutil.rmtree(job.partdir, ignore_errors=True)          # 只清本块：并行修别的块互不干扰
    job.out.unlink(missing_ok=True)
    gaps_rel = rel[:-len('.parquet')] + '.gaps.json'
    remote = {x.path[len(R.REMOTE) + 1:]: x.size
              for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}', f'{R.REMOTE}/{gaps_rel}'])}
    # 原月文件与缺口记录：本机数据根有大小一致的同一份就直接读（只读，不动它），否则从 bucket 下到 WORK/orig
    tmp = WORK / 'orig'
    need = []
    local = R.ROOT / rel
    orig = local if local.exists() and local.stat().st_size == remote.get(rel) else tmp / rel
    if orig != local:
        need.append((f'{R.REMOTE}/{rel}', orig))
    gaps = None
    if gaps_rel in remote:
        lg = R.ROOT / gaps_rel
        gaps = lg if lg.exists() and lg.stat().st_size == remote[gaps_rel] else tmp / gaps_rel
        if gaps != lg:
            need.append((f'{R.REMOTE}/{gaps_rel}', gaps))
    if need:
        for _, q in need:
            q.parent.mkdir(parents=True, exist_ok=True)
        api.download_bucket_files(BUCKET, need, raise_on_missing_files=True)
    try:
        have = split_parts(orig, job)
        if gaps is not None:                # 原有缺口记录放进分片目录，_store_gaps 汇总时一并写回
            shutil.copy(gaps, job.partdir / 'orig.gaps.json')
        dup = [d for d in want if d in have]
        if dup:
            return dict(rel=rel, status='目标日原文件已有，跳过', days=[str(d) for d in dup])
        for d, df in (pre or {}).items():
            T._atomic_parquet(df, job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet', T.PART)
        t0 = time.time()
        T.Downloader(client, log=log).run_job(job)
        import polars as pl
        got = {ymd(v) for v in pl.scan_parquet(job.out).select(pl.col('date').unique()).collect()['date'].to_list()}
        fixed = [d for d in want if d in got]
        still = [d for d in want if d not in got]
        res = dict(rel=rel, fixed=[str(d) for d in fixed], still=[str(d) for d in still],
                   seconds=round(time.time() - t0, 1), old_size=orig.stat().st_size, new_size=job.out.stat().st_size)
        if not same_days(orig, job.out, have):
            res['status'] = '原有日子与原文件不一致，不上传'
            return res
        if not fixed:
            res['status'] = '仍缺，不上传'
            return res
        add = [(str(job.out), f'{R.REMOTE}/{rel}')]
        g = job.out.with_name(job.out.name[:-len('.parquet')] + '.gaps.json')
        if g.exists():
            add.append((str(g), f'{R.REMOTE}/{gaps_rel}'))
        api.batch_bucket_files(BUCKET, add=add)
        info = {x.path: x.size for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}'])}   # 按精确路径查
        ok = info.get(f'{R.REMOTE}/{rel}') == job.out.stat().st_size
        res['status'] = '已补并上传' if ok and not still else ('部分补上并上传' if ok else '上传后远端大小不符')
        res['out'] = str(job.out)          # 新月文件留着，调用方可直接换进本机数据根（不必再从 bucket 下）
        return res
    finally:
        for _, q in need:                  # 只删从 bucket 下到 WORK/orig 的临时件，本机数据根的文件不碰
            q.unlink(missing_ok=True)
        shutil.rmtree(job.partdir, ignore_errors=True)


def sweep(api, client, log=print, budget_s: float = 300) -> list[dict]:
    """队列每轮开跑前插空扫一遍 repair_targets.json：每个目标先对缺的那天发一次请求（服务端无数据约 0.5 s 就回），
    拿到数据才修（用这份响应当日分片，不再请求）。整体限时 budget_s；单个目标出错只记不抛。返回修过的结果。
    已补好的目标：探测有数据 → repair_one 认出"目标日原文件已有" → 跳过（清单不改，补好的下次照样秒过）。"""
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.time()
    targets = json.loads(TARGETS.read_text(encoding='utf-8'))

    def probe(t):
        if time.time() - t0 > budget_s:
            return t, None, None
        rel = t['rel']
        sym = rel.split('/')[1].split('=', 1)[1]
        ep, params, _ = T._parse_name(sym, rel.rsplit('/', 1)[1][:-len('.parquet')])
        d = date.fromisoformat(t['days'][0])
        try:
            df = T.ENDPOINTS[ep](client, sym, d, d, dict(params))
            return t, d, (df if df is not None and not df.is_empty() else None)
        except Exception:  # noqa: BLE001  无数据 / 网络错误：本轮跳过
            return t, d, None

    with ThreadPoolExecutor(4) as ex:
        hits = [x for x in ex.map(probe, targets) if x[2] is not None]
    out = []
    for t, d, df in hits:
        if time.time() - t0 > budget_s:
            break
        try:
            res = repair_one(api, client, t, log=lambda _: None, pre={d: df})
        except Exception as e:  # noqa: BLE001
            res = dict(rel=t['rel'], status=f'出错 {type(e).__name__}: {str(e)[:150]}')
        if not res.get('status', '').startswith('目标日原文件已有'):
            out.append(res)
            log(f"REPAIR {t['rel'].rsplit('/', 1)[1]} {t['days']}：{res['status']}")
    log(f'REPAIR 插空：{len(targets)} 个目标探测 {len(hits)} 个有数据，新补 '
        f"{sum(1 for r in out if r.get('status') == '已补并上传')} 个，用时 {time.time() - t0:.0f}s")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--plan', action='store_true', help='只列目标，不联网')
    a = ap.parse_args(argv)
    targets = json.loads(TARGETS.read_text(encoding='utf-8'))
    print(f'修复目标 {len(targets)} 个文件、{sum(len(t["days"]) for t in targets)} 天', flush=True)
    if a.plan:
        for t in targets:
            print(' ', t['rel'], t['days'])
        return 0
    from huggingface_hub import HfApi
    api = HfApi()
    client = T.make_client('standard')
    out = []
    for i, t in enumerate(targets, 1):
        try:
            res = repair_one(api, client, t, log=lambda s: print(s, flush=True))
        except Exception as e:  # noqa: BLE001  一个文件出错不挡别的，记下来
            res = dict(rel=t['rel'], status=f'出错 {type(e).__name__}: {str(e)[:200]}')
        out.append(res)
        print(f'[{i}/{len(targets)}] {res}', flush=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    rep = WORK / f'repair-{stamp}.json'
    rep.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    api.batch_bucket_files(BUCKET, add=[(str(rep), f'_meta/repair/{rep.name}')])
    from collections import Counter
    print('汇总：', dict(Counter(r['status'].split(' ')[0] for r in out)), '→', f'_meta/repair/{rep.name}', flush=True)
    return 0 if all(r['status'] == '已补并上传' for r in out) else 1


if __name__ == '__main__':
    sys.exit(main())
