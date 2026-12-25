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
    """原月文件按 date 拆成日分片（行序不变），写进 job.partdir；返回原有的日子。
    逐天惰性过滤、流式写出（2026-12-11：以前整月 read_parquet 再 group_by，1 秒报价的大月文件把 runner 内存撑爆）。"""
    import polars as pl
    lf = pl.scan_parquet(src)
    job.partdir.mkdir(parents=True, exist_ok=True)
    days = []
    for v in lf.select(pl.col('date').unique(maintain_order=True)).collect()['date'].to_list():
        d = ymd(v)
        T._atomic_parquet(lf.filter(pl.col('date') == v), job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet', T.PART)
        days.append(d)
    return days


def same_days(old: Path, new: Path, days: list[date]) -> bool:
    """新文件里原有那些天的行与原文件逐行逐值相同（含行序）。逐天比较，内存里同时只有两份一天的数据。"""
    import polars as pl
    ints = [d.year * 10000 + d.month * 100 + d.day for d in days]
    a, b = pl.scan_parquet(old), pl.scan_parquet(new)
    if a.collect_schema() != b.collect_schema():
        return False
    order = a.select(pl.col('date').unique(maintain_order=True)).collect()['date'].to_list()
    kept = [v for v in b.select(pl.col('date').unique(maintain_order=True)).collect()['date'].to_list() if v in set(ints)]
    if order != kept:
        return False
    for v in ints:
        if not a.filter(pl.col('date') == v).collect().equals(b.filter(pl.col('date') == v).collect(), null_equal=True):
            return False
    return True


def _date_int(d: date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def _pre_frame(x):
    """pre 的值：探测时拿到的当天响应，DataFrame，或 sweep_days 落盘的日分片路径（不把几十天的响应都留在内存里）。"""
    import polars as pl
    return pl.read_parquet(x) if isinstance(x, (str, Path)) else x


def splice_month(api, rel: str, want: list[date], pre: dict, log, keep_out: bool = False) -> dict:
    """盘中月文件补整天：缺的那些天都已在 pre 里（探测拿到的当天响应），就不必像 repair_one 那样拆回日分片、
    run_job 重建、再整月比较：原月文件惰性按日期切段，把新的天插到对应位置，流式写出（内存里最多一天），
    核对总行数 = 原行数 + 新增行数、原有各天行数不变、日期顺序不乱，才覆盖上传。.gaps.json 只记原有天的损坏片段，不动它。"""
    import polars as pl
    tmp = WORK / 'orig' / rel
    local = R.ROOT / rel
    remote = {x.path[len(R.REMOTE) + 1:]: x.size for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}'])}
    if rel not in remote:
        return dict(rel=rel, status='出错 远端没有这个文件')
    orig = local if local.exists() and local.stat().st_size == remote[rel] else tmp
    if orig == tmp:
        tmp.parent.mkdir(parents=True, exist_ok=True)
        api.download_bucket_files(BUCKET, [(f'{R.REMOTE}/{rel}', tmp)], raise_on_missing_files=True)
    out = WORK / 'new' / rel
    try:
        old = pl.scan_parquet(orig)
        schema = old.collect_schema()
        order = old.select(pl.col('date').unique(maintain_order=True)).collect()['date'].to_list()
        if order != sorted(order) or old.select((pl.col('date').diff() < 0).any()).collect().item():
            return dict(rel=rel, status='原月文件日期不是升序，不能按日期插入，不上传')
        dup = [str(d) for d in want if _date_int(d) in set(order)]
        if dup:
            return dict(rel=rel, status='目标日原文件已有，跳过', days=dup)
        got, still, rows = {}, [], {}
        for d in want:
            df = _pre_frame(pre[d])
            if df is None or df.is_empty():
                still.append(d)
                continue
            got[d] = df
            rows[_date_int(d)] = df.height
        res = dict(rel=rel, fixed=[str(d) for d in got], still=[str(d) for d in still], old_size=orig.stat().st_size)
        if not got:
            res['status'] = '仍缺，不上传'
            return res
        bad = [str(d) for d, df in got.items() if df.schema != schema]
        if bad:
            res['status'] = f'列名或类型与原文件不一致（{",".join(bad)}），不上传'
            return res
        wrong = [str(d) for d, df in got.items() if df['date'].n_unique() != 1 or df['date'][0] != _date_int(d)]
        if wrong:
            res['status'] = f'响应里的日期与目标日不符（{",".join(wrong)}），不上传'
            return res
        parts, prev = [], None
        for d in sorted(got):
            v = _date_int(d)
            lo = pl.col('date') > prev if prev is not None else pl.lit(True)
            parts += [old.filter(lo & (pl.col('date') < v)), got[d].lazy()]
            prev = v
        parts.append(old.filter(pl.col('date') > prev))
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(out.name + '.tmp')
        pl.concat(parts, how='vertical').sink_parquet(part, maintain_order=True, **T.PARQUET)
        part.replace(out)
        cnt = lambda p: pl.scan_parquet(p).group_by('date', maintain_order=True).len().collect()   # noqa: E731
        a, b = cnt(orig), cnt(out)
        want_b = pl.concat([a, pl.DataFrame({'date': list(rows), 'len': list(rows.values())}, schema=a.schema)]).sort('date')
        if not b.equals(want_b):
            res['status'] = '重写后各天行数或日期顺序不符，不上传'
            return res
        if pl.scan_parquet(out).collect_schema() != schema:
            res['status'] = '重写后列名或类型变了，不上传'
            return res
        api.batch_bucket_files(BUCKET, add=[(str(out), f'{R.REMOTE}/{rel}')])
        info = {x.path: x.size for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}'])}
        ok = info.get(f'{R.REMOTE}/{rel}') == out.stat().st_size
        res.update(new_size=out.stat().st_size, added=sum(rows.values()))
        res['status'] = '已补并上传' if ok and not still else ('部分补上并上传' if ok else '上传后远端大小不符')
        if keep_out:
            res['out'] = str(out)
        return res
    finally:
        if orig == tmp:
            tmp.unlink(missing_ok=True)
        if not keep_out:
            out.unlink(missing_ok=True)


def splice_one(api, client, t: dict, rel: str, sym: str, ep: str, params: dict, want: list, pre: dict | None, log) -> dict:
    """年文件（hive.compact 并成的 EOD / OI）补缺日：拉回年文件，缺的那天单独请求，按 date 稳定排序插回原位；
    原有各行逐行逐值不变、列名与类型一致才覆盖上传。job_at 只认月块，年文件不能走 repair_one 的月块重建。"""
    import polars as pl
    tmp = WORK / 'orig' / rel
    tmp.parent.mkdir(parents=True, exist_ok=True)
    local = R.ROOT / rel
    remote = {x.path[len(R.REMOTE) + 1:]: x.size for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}'])}
    orig = local if local.exists() and local.stat().st_size == remote.get(rel) else tmp
    if orig == tmp:
        api.download_bucket_files(BUCKET, [(f'{R.REMOTE}/{rel}', tmp)], raise_on_missing_files=True)
    try:
        old = pl.read_parquet(orig)
        have = set(old['date'].unique().to_list())
        ints = {d: d.year * 10000 + d.month * 100 + d.day for d in want}
        dup = [d for d in want if ints[d] in have]
        if dup:
            return dict(rel=rel, status='目标日原文件已有，跳过', days=[str(d) for d in dup])
        got, still = [], []
        for d in want:
            df = _pre_frame((pre or {}).get(d))
            if df is None:
                df = T.ENDPOINTS[ep](client, sym, d, d, dict(params))
            (got if df is not None and not df.is_empty() else still).append((d, df))
        res = dict(rel=rel, fixed=[str(d) for d, _ in got], still=[str(d) for d, _ in still], old_size=orig.stat().st_size)
        if not got:
            res['status'] = '仍缺，不上传'
            return res
        bad = [str(d) for d, df in got if df.schema != old.schema]
        if bad:
            res['status'] = f'列名或类型与原文件不一致（{",".join(bad)}），不上传'
            return res
        new = pl.concat([old, *(df for _, df in got)], how='vertical').sort('date', maintain_order=True)
        if not new.filter(~pl.col('date').is_in([ints[d] for d, _ in got])).equals(old, null_equal=True):
            res['status'] = '原有日子与原文件不一致，不上传'
            return res
        out = WORK / 'new' / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        T._atomic_parquet(new, out, T.PARQUET)
        api.batch_bucket_files(BUCKET, add=[(str(out), f'{R.REMOTE}/{rel}')])
        info = {x.path: x.size for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}'])}
        ok = info.get(f'{R.REMOTE}/{rel}') == out.stat().st_size
        res.update(new_size=out.stat().st_size, out=str(out))
        res['status'] = '已补并上传' if ok and not still else ('部分补上并上传' if ok else '上传后远端大小不符')
        return res
    finally:
        tmp.unlink(missing_ok=True)


def repair_one(api, client, t: dict, log, pre: dict | None = None) -> dict:
    """pre：{日: 已拿到的当天原始响应}——服务端对缺日时有时无（2026-12-03 IWM 2024-06-21 探测有、紧接着再请求又无），
    已拿到的直接落成日分片，run_job 不再为它发请求。"""
    rel, want = t['rel'], [date.fromisoformat(x) for x in t['days']]
    sym = rel.split('/')[1].split('=', 1)[1]
    name = rel.rsplit('/', 1)[1]
    ep, params, (a, b) = T._parse_name(sym, name[:-len('.parquet')])
    if '-' in name.rsplit('_', 1)[1]:                       # EOD / OI 的年文件（<规格>_YYYYMM-YYYYMM）：按日拼接，不走月块重建
        return splice_one(api, client, t, rel, sym, ep, params, want, pre, log)
    if pre and all(d in pre for d in want):                 # 缺的天都已拿到：流式插入，不拆分片、不整月进内存（2026-12-11）
        return splice_month(api, rel, want, pre, log)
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
            part = job.partdir / f'{d:%Y%m%d}_{d:%Y%m%d}.parquet'
            if isinstance(df, (str, Path)):
                shutil.copy(df, part)
            else:
                T._atomic_parquet(df, part, T.PART)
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


PROGRESS: dict = {}            # 本轮进度（cloud.repair_round 每分钟读它更新 issue 状态评论）；只经 _prog 改
_PLOCK = __import__('threading').Lock()


def _prog(inc: dict | None = None, **kw) -> None:
    """改 PROGRESS：kw 直接覆盖，inc 里的计数累加（探测在线程池里跑，要加锁）。"""
    with _PLOCK:
        PROGRESS.update(kw)
        for k, v in (inc or {}).items():
            PROGRESS[k] = PROGRESS.get(k, 0) + v


def progress() -> dict:
    with _PLOCK:
        return {**PROGRESS, 'recent': list(PROGRESS.get('recent', []))}


STATE = '_meta/repair/remaining.json'          # bucket 上的动态待补清单（sweep 维护；没有时从 TARGETS 起步）


def remote_days(rel: str, size: int) -> set[date]:
    """远端月文件里有哪些交易日：Range 只取文件尾，读各行组 date 统计（行组的最小、最大值都是真实存在的日期；
    跨天行组中间的日子不算"有"，宁可多探测一次）。读不出就抛错，由调用方记下（2026-12-08 起不再吞成 None）。"""
    import pyarrow.parquet as pq
    from huggingface_hub.utils import build_hf_headers, get_session
    url = f'https://huggingface.co/buckets/{BUCKET}/resolve/{R.REMOTE}/{rel}'

    def get(a, b):
        r = get_session().get(url, headers={**build_hf_headers(), 'Range': f'bytes={a}-{b}'}, follow_redirects=True,
                              timeout=60)
        r.raise_for_status()
        return r.content
    n = min(size, 262144)
    tail = get(size - n, size - 1)
    need = int.from_bytes(tail[-8:-4], 'little') + 8
    if need > len(tail):
        tail = get(size - need, size - 1)
    m = pq.ParquetFile(_Tail(size, tail)).metadata
    ci = m.schema.names.index('date')
    out = set()
    for i in range(m.num_row_groups):
        st = m.row_group(i).column(ci).statistics
        out |= {ymd(st.min), ymd(st.max)}
    return out


class _Tail:
    """只有文件尾的只读文件对象（pyarrow 读元数据只碰文件尾）。"""
    def __init__(self, size, data):
        self.size, self.data, self.pos, self.off, self.closed = size, data, 0, size - len(data), False

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, o, w=0):
        self.pos = o if w == 0 else (self.pos + o if w == 1 else self.size + o)
        return self.pos

    def read(self, n=-1):
        if self.pos < self.off:
            raise OSError(f'读到文件尾之外 {self.pos}')
        end = self.size if n is None or n < 0 else min(self.size, self.pos + n)
        d = self.data[self.pos - self.off: end - self.off]
        self.pos += len(d)
        return d


def load_state(api, log=print) -> list[dict]:
    """bucket 上的动态待补清单；读不到就从仓库的 TARGETS 起步（结果收敛：已补好的会按文件尾再剔一次），但原因要记下。"""
    p = WORK / 'remaining.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        api.download_bucket_files(BUCKET, [(STATE, p)], raise_on_missing_files=True)
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        log(f'REPAIR 读 bucket 清单 {STATE} 失败（{type(e).__name__}: {str(e)[:120]}），从仓库 {TARGETS.name} 起步')
        return json.loads(TARGETS.read_text(encoding='utf-8'))


def save_state(api, left: list[dict]) -> None:
    p = WORK / 'remaining.json'
    p.write_text(json.dumps(left, ensure_ascii=False, indent=1), encoding='utf-8')
    api.batch_bucket_files(BUCKET, add=[(str(p), STATE)])


CRASH_STATE = '_meta/repair/inflight.json'    # 轮间状态：{"inflight": 正在修的 "文件 日" 或 null, "crashes": {"文件 日": 次数},
                                              #   "hot": [上一轮探到有数据、没来得及修的], "cold": [上一轮探过、服务端仍无数据的]}
MAX_CRASH = 3                                 # 同一个目标修到一半整轮中断（runner 被杀、内存闸退出）满这么多次就跳过，等人处理
PROBE_WORKERS = 4                             # 探测并发（Standard 档账户并发上限就是 4）
COLD_EVERY = 3 * 3600                         # 上一轮服务端仍无数据的（cold）隔 3 小时才再探、再读文件尾（2026-12-25 用户要别让它们占着会话空转）
PROBE_SHARE = 0.5                             # 探测最多用整天缺失预算的一半，剩下的留给修（2026-12-11：探测 383 个用了 833s，
                                              #   73 个有数据的一个没修；之后每轮都从头再探一遍，永远修不到）


def _crash_key(t: dict) -> str:
    return f"{t['rel']} {t['days'][0]}"


def load_crashes(api, log=print) -> dict:
    """上一轮修到一半就断了（inflight 还在）：给那个目标记一次中断。读不到（第一次跑 / bucket 出错）就当没有。
    2026-12-11 起：以前每轮都按同样顺序先修到同一个大月文件、同一处把 runner 撑死，清单永远停在第 9 个。"""
    p = WORK / 'inflight.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        api.download_bucket_files(BUCKET, [(CRASH_STATE, p)], raise_on_missing_files=True)
        st = json.loads(p.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return {'inflight': None, 'crashes': {}, 'hot': [], 'cold': []}
    st.setdefault('crashes', {})
    st.setdefault('hot', [])
    st.setdefault('cold', [])
    if st.get('inflight'):
        k = st['inflight']
        st['crashes'][k] = st['crashes'].get(k, 0) + 1
        log(f"REPAIR 上一轮修 {k.rsplit('/', 1)[1]} 时整轮中断（第 {st['crashes'][k]} 次），这轮把它排到最后"
            + (f'；已满 {MAX_CRASH} 次，跳过' if st['crashes'][k] >= MAX_CRASH else ''))
        st['inflight'] = None
    return st


def save_crashes(api, st: dict, log=print) -> bool:
    """写不上不挡修复：最坏是下一轮认不出中断、照旧再试一次。"""
    p = WORK / 'inflight.json'
    try:
        p.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding='utf-8')
        api.batch_bucket_files(BUCKET, add=[(str(p), CRASH_STATE)])
        return True
    except Exception as e:  # noqa: BLE001
        log(f'REPAIR 中断标记写不上 bucket（{type(e).__name__}: {str(e)[:120]}），继续修')
        return False


def sweep_days(api, client, log=print, budget_s: float = 300) -> dict:
    """队列每轮开跑前插空补整天缺失，清单是 bucket 上的动态 STATE：
      1. 先读每个目标远端月文件的文件尾（一次 Range 请求），目标日已在 → 已补好，移出清单（不探测、不下整月）；
      2. 剩下的对缺的那天各发一次请求（服务端无数据约 0.5 s 就回），有数据才修（响应直接当日分片）；
      3. 清单有变化就写回 bucket。整体限时 budget_s；单个目标出错只记不抛。
    服务端「无数据」与请求出错（断流、超时、权限……按 thetadl._kind 分）分开计数；出错、文件尾读不出、超时没探测 / 没修、
    写回失败都逐条记日志并放进返回值（2026-12-08 起：以前都吞成"仍无数据"，分不出是服务端没恢复还是我们没问到）。
    返回 dict：out 修过的结果、done 远端已补好移出数、left 还剩、nodata 服务端仍无数据数、probe_err / tail_err / fix_err
    出错明细（"文件名 日：原因"）、skipped 时间预算用完没探测或没修的数、save_err 清单写回失败的原因（没有是 None）。"""
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.time()
    state = load_state(api, log)
    crash0 = load_crashes(api, log)
    cold_due = time.time() - float(crash0.get('cold_at') or 0) > COLD_EVERY
    if not cold_due:                    # 冷门这轮不碰：不读文件尾、不探测，原样留在清单和 cold 里
        cold0 = set(crash0['cold'])
        held = [t for t in state if _crash_key(t) in cold0]
        state = [t for t in state if _crash_key(t) not in cold0]
        if held:
            log(f'REPAIR 服务端仍无数据的 {len(held)} 条这轮不探（每 {COLD_EVERY // 3600} 小时探一遍）')
    else:
        held = []
    size = {x.path[len(R.REMOTE) + 1:]: x.size
            for x in api.get_bucket_paths_info(BUCKET, [f"{R.REMOTE}/{t['rel']}" for t in state])}
    name = lambda t: f"{t['rel'].rsplit('/', 1)[1]} {t['days'][0]}"   # noqa: E731

    def tail(t):
        if t['rel'] not in size:
            return None, '远端没有这个文件'
        try:
            return remote_days(t['rel'], size[t['rel']]), None
        except Exception as e:  # noqa: BLE001  读不出照常去探测，但要报出来
            return None, f'{type(e).__name__}: {str(e)[:120]}'

    _prog(phase='整天缺失', step='读文件尾', total=len(state), done=0, fixed=0, current='', t0=t0, budget=budget_s)
    with ThreadPoolExecutor(8) as ex:
        tails = dict(zip([t['rel'] for t in state], ex.map(tail, state)))
    tail_err = [f'{name(t)}：{tails[t["rel"]][1]}' for t in state if tails[t['rel']][1]]
    for s in tail_err:
        log(f'REPAIR 文件尾读不出 {s}')
    done = [t for t in state if tails[t['rel']][0] and date.fromisoformat(t['days'][0]) in tails[t['rel']][0]]
    targets = [t for t in state if t not in done]
    # 探测顺序：上一轮探到有数据没来得及修的 → 上一轮没探到的 → 上一轮服务端仍无数据的（轮流探，不总是同一批排前面）
    crash = load_crashes(api, log)
    seen = crash['crashes']
    hot, cold = set(crash['hot']), set(crash['cold'])
    targets.sort(key=lambda t: 0 if _crash_key(t) in hot else (2 if _crash_key(t) in cold else 1))
    probe_until = t0 + budget_s * PROBE_SHARE
    _prog(step='逐个探测缺的那天', total=len(targets), done=0, moved=len(done))

    def probe(t):
        """返回 (目标, 日, 当天数据 DataFrame 或者一个说明字符串：'无数据' / '超时' / '出错 …')。"""
        if time.time() > probe_until:
            return t, None, '超时'
        rel = t['rel']
        sym = rel.split('/')[1].split('=', 1)[1]
        ep, params, _ = T._parse_name(sym, rel.rsplit('/', 1)[1][:-len('.parquet')])
        d = date.fromisoformat(t['days'][0])
        _prog({'done': 1}, current=name(t))
        try:
            df = T.ENDPOINTS[ep](client, sym, d, d, dict(params))
        except Exception as e:  # noqa: BLE001  按类型分：服务端无数据是预期，其余是我们没问到
            if T._kind(e) == 'nodata':
                return t, d, '无数据'
            return t, d, f'出错 {T._kind(e)} {type(e).__name__}: {str(e)[:120]}'
        if df is None or df.is_empty():
            return t, d, '无数据'
        # 拿到的当天响应落盘（zstd 1），只留路径：以前几十天的 1 秒报价响应全攥在内存里，再叠上重建月文件就把 runner 撑爆
        f = hits_dir / f'{len(rel)}_{abs(hash((rel, d))):x}.parquet'
        T._atomic_parquet(df, f, T.PART)
        return t, d, f

    hits_dir = WORK / 'hits'
    shutil.rmtree(hits_dir, ignore_errors=True)
    hits_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(PROBE_WORKERS) as ex:
        probed = list(ex.map(probe, targets))
    hits = [x for x in probed if not isinstance(x[2], str)]
    notes = [x[2] for x in probed if isinstance(x[2], str)]      # DataFrame 不能和字符串用 == 比
    nodata, skipped = notes.count('无数据'), notes.count('超时')
    probe_err = [f'{name(t)}：{r[3:]}' for t, _, r in probed if isinstance(r, str) and r.startswith('出错')]
    for s in probe_err:
        log(f'REPAIR 探测出错 {s}')
    out, fixed, fix_err, crashed = [], set(), [], []
    hits.sort(key=lambda x: seen.get(_crash_key(x[0]), 0))     # 以前中断过的排到最后：先把能修的修掉
    _prog(step='有数据的重建上传', total=len(hits), done=0, hits=len(hits))
    for t, d, df in hits:
        _prog({'done': 1}, current=name(t))
        if seen.get(_crash_key(t), 0) >= MAX_CRASH:
            crashed.append(f'{name(t)}：已有 {seen[_crash_key(t)]} 次修到一半整轮中断，跳过，需单独处理')
            continue
        if time.time() - t0 > budget_s:
            skipped += 1                   # 有数据但没时间修：留在清单里，下一轮再探
            continue
        save_crashes(api, {**crash, 'inflight': _crash_key(t)}, log)   # 修之前先记下：这次要是整轮断了，下一轮知道是谁
        try:
            res = repair_one(api, client, t, log=lambda _: None, pre={d: df})
        except Exception as e:  # noqa: BLE001
            res = dict(rel=t['rel'], status=f'出错 {type(e).__name__}: {str(e)[:150]}')
        finally:
            Path(df).unlink(missing_ok=True)
        st = res.get('status', '')
        if st == '已补并上传' or st.startswith('目标日原文件已有'):
            _prog({'fixed': 1})
            fixed.add((t['rel'], t['days'][0]))   # 按（文件, 日）记：同一月文件可有多条（一天一条），补上一天不能连带移出别的天
        if st.startswith('出错') or st == '上传后远端大小不符' or ('不上传' in st and st != '仍缺，不上传'):
            fix_err.append(f'{name(t)}：{st}')
        if not st.startswith('目标日原文件已有'):
            out.append(res)
            log(f"REPAIR {t['rel'].rsplit('/', 1)[1]} {t['days']}：{st}")
    shutil.rmtree(hits_dir, ignore_errors=True)
    # 本轮正常走完：清掉 inflight（含上一轮遗留的），补好的不再记中断；记下哪些有数据没修、哪些仍无数据，下一轮排序用
    fixed_keys = {f'{r} {d}' for r, d in fixed}
    probed_now = {_crash_key(t): r for t, _, r in probed}
    hot_next = [k for k, r in probed_now.items() if not isinstance(r, str) and k not in fixed_keys]
    unseen = lambda k: probed_now.get(k, '超时') == '超时'                                # noqa: E731  这轮没轮到探测
    hot_next += [k for k in crash['hot'] if unseen(k) and k not in fixed_keys]              # 老热点、老冷门原样留着
    cold_next = [k for k, r in probed_now.items() if r == '无数据']
    cold_next += [k for k in crash['cold'] if unseen(k)]
    save_crashes(api, {'inflight': None, 'crashes': {k: n for k, n in seen.items() if k not in fixed_keys},
                       'hot': hot_next, 'cold': cold_next,
                       'cold_at': time.time() if cold_due else crash0.get('cold_at', 0)}, log)
    left = [t for t in targets if (t['rel'], t['days'][0]) not in fixed]
    save_err = None
    if len(left) != len(state):
        try:
            # 写回前重读远端清单，只删本轮移出的条目：本轮跑的十几分钟里别处（本机核查）加进去的条目不被覆盖掉
            gone = {(t['rel'], t['days'][0]) for t in done} | fixed
            save_state(api, [t for t in load_state(api, log) if (t['rel'], t['days'][0]) not in gone])
        except Exception as e:  # noqa: BLE001  写回失败：下一轮按文件尾再剔一次，结果不变；但要报出来
            save_err = f'{type(e).__name__}: {str(e)[:120]}'
            log(f'REPAIR 清单写回 bucket 失败：{save_err}')
    log(f'REPAIR 插空：清单 {len(state)} 个，远端已补好 {len(done)} 个移出，探测 {len(targets)} 个：有数据 {len(hits)}、'
        f'无数据 {nodata}、探测出错 {len(probe_err)}、超时没探测或没修 {skipped}；文件尾读不出 {len(tail_err)}；'
        f"新补 {sum(1 for r in out if r.get('status') == '已补并上传')} 个，修复出错 {len(fix_err)}，"
        f'多次中断跳过 {len(crashed)}，还剩 {len(left) + len(held)}（其中这轮没探的冷门 {len(held)}），用时 {time.time() - t0:.0f}s')
    for s_ in crashed:
        log(f'REPAIR {s_}')
    return dict(out=out, done=len(done), left=len(left) + len(held), nodata=nodata + len(held), probe_err=probe_err, tail_err=tail_err,
                fix_err=fix_err, skipped=skipped, save_err=save_err, crashed=crashed, held_cold=len(held))


# ------------------------------------------------------------------ 部分缺失：.gaps.json 里的单个合约·日（2026-12-10）

GAPS_STATE = '_meta/repair/gaps.json'     # [{rel, date, expiration, right, strike, tries}]；'check': 'band' 的条目表示整天按现价带重新核对合约


def gap_key(g: dict) -> tuple:
    return (g['rel'], g['date'], g.get('expiration'), g.get('right'), g.get('strike'), g.get('check'))


def gap_fetch(client, ep: str, sym: str, d: date, params: dict, e: date, right: str, k: float):
    """单个合约·日：现价带（1 秒）与下载时一样 right='both' 一个请求；其余（_isolate 拆出来的）按单边、行权价请求。"""
    if ep == 'option-quote-band':
        return client.option_history_quote(symbol=sym, expiration=e, strike=f'{k:.3f}', right='both', date=d,
                                           interval=params['interval'], start_time=T._hms(params['start']),
                                           end_time=T._hms(params['end']))
    return T.ENDPOINTS[ep].fetch(client, sym, d, dict(params), e, right, k)


def insert_contract(day, add, band: bool):
    """把一个合约的行插进当天的行里：下载时一天内按（到期日，[单边 put 先 call 后]，行权价）依次串接，
    插在第一个排在它后面的行之前，原有行顺序不动。"""
    import polars as pl
    e, k = add['expiration'][0], add['strike'][0]
    after = (pl.col('expiration') > e) | ((pl.col('expiration') == e) & (pl.col('strike') > k))
    if not band:
        r = 1 if add['right'][0] == 'C' else 0
        rank = (pl.col('right') == 'C').cast(pl.Int8)
        after = (pl.col('expiration') > e) | ((pl.col('expiration') == e) & (rank > r)) | \
                ((pl.col('expiration') == e) & (rank == r) & (pl.col('strike') > k))
    hit = day.select(after.arg_true().first()).item()
    i = day.height if hit is None else hit
    return pl.concat([day.slice(0, i), add, day.slice(i)], how='vertical')


def gapfix_file(api, client, rel: str, entries: list[dict], log, deadline: float) -> dict:
    """一个文件的部分缺失：先逐个合约请求（拿不到就不下文件）；有拿到的才拉回文件，按天插回、其它天流式原样拷贝，
    核对行数与原有行逐值不变，重写 .gaps.json（只去掉补上的那些），覆盖上传。返回 {fixed: [...], still: [...], status}。"""
    import polars as pl
    sym = rel.split('/')[1].split('=', 1)[1]
    name = rel.rsplit('/', 1)[1]
    ep, params, _ = T._parse_name(sym, name[:-len('.parquet')])
    band = ep == 'option-quote-band'
    gaps_rel = rel[:-len('.parquet')] + '.gaps.json'
    root = WORK / 'gapfix'
    orig, gfile = root / 'orig' / rel, root / 'orig' / gaps_rel

    def pull():
        if orig.exists():
            return
        need = [(f'{R.REMOTE}/{rel}', orig)]
        if any(x.path == f'{R.REMOTE}/{gaps_rel}' for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{gaps_rel}'])):
            need.append((f'{R.REMOTE}/{gaps_rel}', gfile))
        for _, q in need:
            q.parent.mkdir(parents=True, exist_ok=True)
        api.download_bucket_files(BUCKET, need, raise_on_missing_files=True)
    todo = [g for g in entries if not g.get('check')]
    checked = False
    try:
        for g in [g for g in entries if g.get('check') == 'band']:      # 行数异常少、没有 .gaps.json 记录的天：按现价带重算应有的合约
            pull()
            d = date.fromisoformat(g['date'])
            v = d.year * 10000 + d.month * 100 + d.day
            have = set(pl.scan_parquet(orig).filter(pl.col('date') == v).select('expiration', 'strike').unique()
                       .collect().iter_rows())
            for e, k in T._band_contracts(client, sym, d, params):
                if (e.year * 10000 + e.month * 100 + e.day, k) not in have:
                    todo.append({'rel': rel, 'date': g['date'], 'expiration': e.isoformat(), 'right': 'both', 'strike': k})
        checked = True
        seen = set()
        todo = [g for g in todo if not (gap_key(g) in seen or seen.add(gap_key(g)))]   # 核对算出的与 .gaps.json 记的可能重叠
        got, still = [], []
        for g in todo:
            if time.time() > deadline:
                still.append({**g, 'why': '超时没请求'})
                continue
            d, e = date.fromisoformat(g['date']), date.fromisoformat(g['expiration'])
            try:
                df = gap_fetch(client, ep, sym, d, params, e, g['right'], float(g['strike']))
            except Exception as err:  # noqa: BLE001  按类型记下：无数据 / 仍损坏 / 其它，都留在清单里
                still.append({**g, 'why': f'{T._kind(err)} {type(err).__name__}: {str(err)[:120]}'})
                continue
            if df is None or df.is_empty():
                still.append({**g, 'why': '无数据'})
            else:
                got.append((g, df))
        res = dict(rel=rel, fixed=[gap_key(g) for g, _ in got], still=still, checked=checked)
        if not got:
            res['status'] = '没有拿到数据，不改文件'
            return res
        pull()
        old = pl.scan_parquet(orig)
        schema = old.collect_schema()
        bad = [g for g, df in got if df.schema != schema]
        if bad:
            res.update(fixed=[], status=f'返回的列名或类型与原文件不一致（{len(bad)} 个），不上传')
            return res
        # 清单可能过期（之后整月重下时已拿到）：当天文件里已有这个合约的，不再插（否则重复），直接算补好
        num = lambda s: int(s.replace('-', ''))                                         # noqa: E731
        keys = pl.LazyFrame([dict(date=num(g['date']), expiration=num(g['expiration']), strike=float(g['strike']))
                             for g, _ in got]).cast({'date': schema['date'], 'expiration': schema['expiration']})
        cols = ['date', 'expiration', pl.col('strike').cast(pl.Float64)] + ([] if band else ['right'])   # 单边请求：另一边在不算有
        have = set(old.select(cols).join(keys, on=['date', 'expiration', 'strike'], how='semi').unique().collect().iter_rows())

        def present(g, df):
            k = (num(g['date']), num(g['expiration']), float(g['strike']))
            return (k in have) if band else ((*k, df['right'][0]) in have)
        already = [g for g, df in got if present(g, df)]
        got = [(g, df) for g, df in got if not present(g, df)]
        if not got:
            res['status'] = f'{len(already)} 个已在文件里（清单过期），不改文件'
            return res
        by_day: dict[int, list] = {}
        for g, df in got:
            d = date.fromisoformat(g['date'])
            by_day.setdefault(d.year * 10000 + d.month * 100 + d.day, []).append(df)
        parts, prev, added = [], None, 0
        for v in sorted(by_day):
            lo = pl.col('date') > prev if prev is not None else pl.lit(True)
            parts.append(old.filter(lo & (pl.col('date') < v)))
            day = old.filter(pl.col('date') == v).collect()
            new = day.with_columns(pl.lit(False).alias('_add'))
            for df in sorted(by_day[v], key=lambda x: (x['expiration'][0], x['strike'][0], x['right'][0])):
                new = insert_contract(new, df.with_columns(pl.lit(True).alias('_add')), band)
                added += df.height
            if not new.filter(~pl.col('_add')).drop('_add').equals(day, null_equal=True):
                res.update(fixed=[], status=f'{v} 原有行插入后不一致，不上传')
                return res
            parts.append(new.drop('_add').lazy())
            prev = v
        parts.append(old.filter(pl.col('date') > prev))
        out = root / 'new' / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + '.tmp')
        pl.concat(parts, how='vertical').sink_parquet(tmp, maintain_order=True, **T.PARQUET)
        tmp.replace(out)
        n_old = pl.scan_parquet(orig).select(pl.len()).collect().item()
        n_new = pl.scan_parquet(out).select(pl.len()).collect().item()
        cnt = lambda p: pl.scan_parquet(p).group_by('date').len().sort('date').collect()   # noqa: E731
        a, b = cnt(orig), cnt(out)
        other = lambda t: t.filter(~pl.col('date').is_in(list(by_day)))                    # noqa: E731
        if n_new != n_old + added or not other(a).equals(other(b)):
            res.update(fixed=[], status=f'重写后行数不符（原 {n_old} + 补 {added} ≠ 新 {n_new}），不上传')
            return res
        fixed = {(g['date'], g['expiration'], g['right'], float(g['strike'])) for g in [*(g for g, _ in got), *already]}
        left = []
        if gfile.exists():
            left = [x for x in json.loads(gfile.read_text(encoding='utf-8'))['gaps']
                    if (x['date'], x['expiration'], x['right'], float(x['strike'])) not in fixed]
        add = [(str(out), f'{R.REMOTE}/{rel}')]
        delete = []
        if left:
            gnew = root / 'new' / gaps_rel
            gnew.write_text(json.dumps({'gaps': left}, ensure_ascii=False), encoding='utf-8')
            add.append((str(gnew), f'{R.REMOTE}/{gaps_rel}'))
        elif gfile.exists():
            delete.append(f'{R.REMOTE}/{gaps_rel}')
        api.batch_bucket_files(BUCKET, add=add, delete=delete or None)
        info = {x.path: x.size for x in api.get_bucket_paths_info(BUCKET, [f'{R.REMOTE}/{rel}'])}
        ok = info.get(f'{R.REMOTE}/{rel}') == out.stat().st_size
        res['status'] = f'补上 {len(got)} 个合约·日、{added} 行并上传' if ok else '上传后远端大小不符'
        if not ok:
            res['fixed'] = []
        return res
    finally:
        shutil.rmtree(root, ignore_errors=True)


def gap_sweep(api, client, log=print, budget_s: float = 300) -> dict:
    """部分缺失插空补：读 bucket 的 GAPS_STATE，按试过次数从少到多、同文件一组，在预算内逐个请求；补上的移出，
    其余 tries+1 写回（写回前重读远端，只改本轮碰过的条目）。"""
    import collections
    t0 = time.time()
    p = WORK / 'gaps.json'
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        api.download_bucket_files(BUCKET, [(GAPS_STATE, p)], raise_on_missing_files=True)
        state = json.loads(p.read_text(encoding='utf-8'))
    except Exception as e:  # noqa: BLE001
        log(f'GAPS 读 {GAPS_STATE} 失败（{type(e).__name__}: {str(e)[:120]}），本轮不补部分缺失')
        return dict(files=0, fixed=0, left=None, err=[f'读清单：{type(e).__name__}'])
    groups = collections.defaultdict(list)
    for g in sorted(state, key=lambda g: g.get('tries', 0)):
        groups[g['rel']].append(g)
    order = sorted(groups, key=lambda r: min(g.get('tries', 0) for g in groups[r]))
    fixed, touched, errs, out = set(), set(), [], []
    _prog(phase='部分缺失', step='逐合约请求、有数据才改文件', total=len(order), done=0, fixed=0, current='', t0=t0,
          budget=budget_s, entries=len(state))
    for rel in order:
        if time.time() - t0 > budget_s:
            break
        _prog({'done': 1}, current=f"{rel.rsplit('/', 1)[1]}（{len(groups[rel])} 条）")
        try:
            r = gapfix_file(api, client, rel, groups[rel], log, deadline=t0 + budget_s)
        except Exception as e:  # noqa: BLE001  一个文件出错不挡别的，但要报出来
            r = dict(rel=rel, fixed=[], still=[], status=f'出错 {type(e).__name__}: {str(e)[:150]}')
            errs.append(f'{rel.rsplit("/", 1)[1]}：{r["status"]}')
        fixed |= set(r['fixed'])
        _prog({'fixed': len(r['fixed'])})
        touched |= {gap_key(g) for g in groups[rel] if not g.get('check')} | {gap_key(g) for g in r.get('still', [])}
        out.append(r)
        log(f"GAPS {rel.rsplit('/', 1)[1]}：{r['status']}（补上 {len(r['fixed'])}，仍缺 {len(r.get('still', []))}）")
    # 写回：重读远端；补上的删，碰过的 tries+1；band 核对条目换成算出来的具体合约
    if out:
        try:
            api.download_bucket_files(BUCKET, [(GAPS_STATE, p)], raise_on_missing_files=True)
            cur = json.loads(p.read_text(encoding='utf-8'))
        except Exception:  # noqa: BLE001
            cur = state
        new_still = {gap_key(g): g for r in out for g in r.get('still', [])}
        checked = {r['rel'] for r in out if r.get('checked')}      # 核对没做完（出错）的 band 条目留着下轮再算
        left = []
        for g in cur:
            k = gap_key(g)
            if k in fixed or (g.get('check') and g['rel'] in checked):
                continue
            if k in touched:
                g = {**g, 'tries': g.get('tries', 0) + 1}
                if k in new_still:
                    g['why'] = new_still[k].get('why')
            left.append(g)
        have = {gap_key(g) for g in left}
        left += [{**{x: g[x] for x in ('rel', 'date', 'expiration', 'right', 'strike')}, 'tries': 1, 'why': g.get('why')}
                 for k, g in new_still.items() if k not in have and k not in fixed]
        p.write_text(json.dumps(left, ensure_ascii=False, indent=1), encoding='utf-8')
        api.batch_bucket_files(BUCKET, add=[(str(p), GAPS_STATE)])
    else:
        left = state
    log(f'GAPS 部分缺失：{len(out)} 个文件，补上 {len(fixed)} 个合约·日，清单还剩 {len(left)}，出错 {len(errs)}，'
        f'用时 {time.time() - t0:.0f}s')
    return dict(files=len(out), fixed=len(fixed), left=len(left), err=errs, out=out)


DAY_SHARE = 0.6     # 整天缺失先用预算的六成；剩下的（含整天那段没用完的）给部分缺失


def sweep(api, client, log=print, budget_s: float = 300) -> dict:
    """theta-repair 与 theta-queue 开跑前的入口：先补整天缺失（sweep_days），再在剩余预算里补部分缺失（gap_sweep）。
    返回 sweep_days 的结果，另加 gaps（gap_sweep 的结果）、days_left；left = 两张清单合计还剩多少
    （部分缺失清单读不出时按 1 计，免得工作流误以为补完而自停）。"""
    import collections
    t0 = time.time()
    with _PLOCK:
        PROGRESS.clear()
        PROGRESS.update(round_t0=t0, round_budget=budget_s, recent=collections.deque(maxlen=10))

    def say(s):
        with _PLOCK:
            PROGRESS['recent'].append(f'{datetime.now(timezone.utc):%H:%M:%S} {s}')
        log(s)
    res = sweep_days(api, client, log=say, budget_s=budget_s * DAY_SHARE)
    _prog(days_res=dict(left=res['left'], done=res['done'], nodata=res['nodata'], skipped=res['skipped'],
                        new=sum(1 for x in res['out'] if x.get('status') == '已补并上传'),
                        err=len(res['probe_err']) + len(res['tail_err']) + len(res['fix_err']),
                        crashed=len(res.get('crashed') or [])))
    g = gap_sweep(api, client, log=say, budget_s=max(0.0, budget_s - (time.time() - t0)))
    _prog(phase='完成', step='', current='')
    res.update(gaps=g, days_left=res['left'], left=res['left'] + (1 if g['left'] is None else g['left']))
    return res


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
