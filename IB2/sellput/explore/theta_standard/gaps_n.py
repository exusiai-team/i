"""漏登记的部分缺失（2026-12-24）：把 bucket 上各文件 .gaps.json 里有、补漏清单 _meta/repair/gaps.json 里没有的合约·日补登记，
再用逐笔 tick 还原 1 分钟 / 1 秒报价（rebuild_tick，规则同 12-22 第一批），另存 rebuilt/、读回核对。

根因：gaps.json 只在 2026-12-10 按当时的 .gaps.json 建过一次（commit 1b29970），之后新下的文件（B12 的 dte45 1 分钟、B7–B14 等）
落盘时写了自己的 .gaps.json，但没有任何步骤把它们加进清单，补漏就看不见。register() 每次全量对一遍，cloud.py 隔几小时调一次。

同时修 12-22 第一批：开盘那一分钟（09:30）在 tick 里还没有报价时，旧还原把这一行丢了（43 个合约·日从 09:31 开始）；
官方 1 分钟照样出这一行、报价列全是 0，rebuild_tick.asof 现在照官方补上。第一批全部重新还原，合并进原文件。

可跨轮续做：进度存 PROG；没做完返回 unfinished。官方文件一概不动；清单只加不删（补上的由 gap_sweep 照旧移出）。"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import repair
import rebuild_tick as RB

R, T = repair.R, repair.T
PROG = '_meta/repair/gaps_n_progress.json'
REG_META = '_meta/repair/gaps_register.json'
WORK = repair.WORK / 'gaps_n'
CSV107 = Path(__file__).resolve().parent / 'audit' / 'unregistered_1m_107.json'


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _dl(api, remote: str, local: Path):
    local.parent.mkdir(parents=True, exist_ok=True)
    api.download_bucket_files(repair.BUCKET, [(remote, local)], raise_on_missing_files=True)
    return local


def _jload(api, remote: str, default):
    p = WORK / ('_' + remote.replace('/', '_'))
    try:
        return json.loads(_dl(api, remote, p).read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def _jsave(api, remote: str, obj):
    p = WORK / ('_' + remote.replace('/', '_'))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    api.batch_bucket_files(repair.BUCKET, add=[(str(p), remote)])


def _k(rel, d, e, rt, k):
    rt = {'C': 'call', 'P': 'put'}.get(rt, rt)
    return (rel, str(d), str(e) if e else None, rt, round(float(k), 4) if k is not None else None)


def register(api, log=print) -> dict:
    """全量对一遍：bucket extra/ 下全部 .gaps.json 的条目，清单里没有的补登记（tries 0）。"""
    files = [it.path for it in api.list_bucket_tree(repair.BUCKET, prefix=R.REMOTE, recursive=True)
             if getattr(it, 'type', 'file') == 'file' and it.path.endswith('.gaps.json')]
    work = WORK / 'gj'
    pairs = [(p, work / p) for p in files]
    for _, q in pairs:
        q.parent.mkdir(parents=True, exist_ok=True)
    for i in range(0, len(pairs), 200):
        api.download_bucket_files(repair.BUCKET, pairs[i:i + 200], raise_on_missing_files=False)
    found = []
    bad = []
    for p, q in pairs:
        rel = p[len(R.REMOTE) + 1:-len('.gaps.json')] + '.parquet'
        try:
            for g in json.loads(q.read_text(encoding='utf-8')).get('gaps', []):
                found.append(dict(rel=rel, date=g['date'], expiration=g.get('expiration'), right=g.get('right'),
                                  strike=g.get('strike'), err=str(g.get('error', ''))[:160]))
        except Exception as e:  # noqa: BLE001
            bad.append(f'{p}：{type(e).__name__}')
        q.unlink(missing_ok=True)
    p = WORK / 'gaps_state.json'
    _dl(api, repair.GAPS_STATE, p)
    state = json.loads(p.read_text(encoding='utf-8'))
    have = {_k(g['rel'], g['date'], g.get('expiration'), g.get('right'), g.get('strike')) for g in state}
    add, seen = [], set()
    for g in found:
        k = _k(g['rel'], g['date'], g['expiration'], g['right'], g['strike'])
        if k in have or k in seen:
            continue
        seen.add(k)
        add.append({'rel': g['rel'], 'date': g['date'], 'expiration': g['expiration'], 'right': g['right'],
                    'strike': g['strike'], 'tries': 0, 'why': f'2026-12-24 补登记：.gaps.json 有、清单没有（{g["err"][:80]}）'})
    if add:
        _dl(api, repair.GAPS_STATE, p)          # 写前重读
        cur = json.loads(p.read_text(encoding='utf-8'))
        hv = {_k(g['rel'], g['date'], g.get('expiration'), g.get('right'), g.get('strike')) for g in cur}
        cur += [g for g in add if _k(g['rel'], g['date'], g['expiration'], g['right'], g['strike']) not in hv]
        p.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding='utf-8')
        api.batch_bucket_files(repair.BUCKET, add=[(str(p), repair.GAPS_STATE)])
        state = cur
    by = defaultdict(int)
    for g in add:
        by[g['rel'].split('/')[0]] += 1
    # 对照数据核查线程的 107 个
    chk = {}
    try:
        lst = json.loads(CSV107.read_text(encoding='utf-8'))
        fk = {(g['rel'].rsplit('/', 1)[1], int(g['date'].replace('-', '')), int(str(g['expiration']).replace('-', '')),
               round(float(g['strike']), 4), {'call': 'C', 'put': 'P'}.get(g['right'], g['right'])) for g in found}
        sk = {(g['rel'].rsplit('/', 1)[1], int(g['date'].replace('-', '')), int(str(g.get('expiration') or 0).replace('-', '')),
               round(float(g.get('strike') or 0), 4), {'call': 'C', 'put': 'P'}.get(g.get('right'), g.get('right'))) for g in state}
        rows = [(a, b, c, round(float(d), 4), e) for a, b, c, d, e in lst]
        chk = dict(total=len(rows), in_gaps_files=sum(r in fk for r in rows), registered_now=sum(r in sk for r in rows),
                   missing=[r for r in rows if r not in fk][:20])
    except Exception as e:  # noqa: BLE001
        chk = dict(err=f'{type(e).__name__}: {str(e)[:120]}')
    res = dict(files=len(files), entries=len(found), added=len(add), by_dataset=dict(by), state=len(state), bad=bad[:10],
               check_107=chk, at=_now())
    _jsave(api, REG_META, res)
    log('GAPSN register ' + json.dumps(res, ensure_ascii=False, default=str))
    return res


def rebuild(api, client, log, st, deadline) -> dict:
    """清单里全部报价类条目（1 分钟、1 秒）用 tick 还原；同一文件一组，合并进 rebuilt/<rel>（替换同一合约·日，其余照留）。"""
    import polars as pl
    p = WORK / 'gaps_state.json'
    _dl(api, repair.GAPS_STATE, p)
    state = json.loads(p.read_text(encoding='utf-8'))
    groups = defaultdict(list)
    for g in state:
        if g.get('check') or not g.get('expiration'):
            continue
        if '/option_quote_' not in '/' + g['rel'] and not g['rel'].startswith('option_quoteb_'):
            continue
        groups[g['rel']].append(g)
    done = st.setdefault('done_rels', {})
    rb = RB.Rebuilder(client, log)
    for rel in sorted(groups):
        if rel in done:
            continue
        if time.time() > deadline:
            return dict(unfinished=True)
        recs = []
        for g in groups[rel]:
            try:
                recs.append(rb.one(g))
            except Exception as ex:  # noqa: BLE001
                recs.append(dict(rel=rel, date=g['date'], status=f'出错 {type(ex).__name__}: {str(ex)[:150]}'))
        ok = [r for r in recs if r.get('status') == '已还原']
        out = dict(n=len(recs), ok=len(ok), stat=defaultdict(int))
        for r in recs:
            s = r.get('status', '')
            out['stat'][s.split('：')[0].split(' ')[0] if not s.startswith('相邻') else '相邻正常日一致率不够'] += 1
            log('GAPSN rebuild ' + json.dumps({k: v for k, v in r.items() if k != '_df'}, ensure_ascii=False, default=str))
        if ok:
            new = pl.concat([r['_df'] for r in ok], how='vertical')
            f = WORK / 'out' / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            old_entries = []
            has_old = bool(api.get_bucket_paths_info(repair.BUCKET, [f'{RB.PREFIX}/{rel}']))
            if has_old:     # 合并：已有还原文件里别的合约·日照留，同一合约·日换成这次的；合并出错就不写，留到下一轮
                try:
                    q = _dl(api, f'{RB.PREFIX}/{rel}', WORK / 'old' / rel)
                    old = pl.read_parquet(q)
                    ck = [c for c in ('date', 'expiration', 'strike', 'right') if c in old.columns]
                    old = old.join(new.select(ck).unique(), on=ck, how='anti')
                    new = pl.concat([old.select(new.columns).cast(new.schema), new], how='vertical')
                    q.unlink(missing_ok=True)
                    old_entries = json.loads(_dl(api, f'{RB.PREFIX}/{rel}.json', WORK / 'old' / (rel + '.json'))
                                             .read_text(encoding='utf-8')).get('entries', [])
                except Exception as ex:  # noqa: BLE001
                    out['readback'] = f'合并旧还原文件出错，没写：{type(ex).__name__}: {str(ex)[:120]}'
                    log(f'GAPSN {rel}：{out["readback"]}')
                    continue
            new = new.sort([c for c in ('date', 'ms_of_day', 'expiration', 'right', 'strike') if c in new.columns])
            T._atomic_parquet(new, f, T.PARQUET)
            ek = lambda r: (r.get('date'), str(r.get('expiration')), r.get('right'), float(r.get('strike') or 0))  # noqa: E731
            nk = {ek(r) for r in ok}
            entries = [e for e in old_entries if ek(e) not in nk] + [{k: v for k, v in r.items() if k != '_df'} for r in ok]
            meta = dict(note='ThetaData 汇总报价对这些合约·日报服务端数据损坏；本文件由同一合约·日的 tick 逐笔报价还原，'
                             '不是官方汇总值。官方文件未改动。', created=_now(),
                        rule='每个时刻点取 ms_of_day ≤ 该时刻的最后一笔 tick 报价；该时刻以前当天还没有报价的时刻点（多是 09:30）'
                             '照官方出一行、报价列为 0（2026-12-24 起；12-22 第一批漏了这一行，已重新还原）',
                        entries=entries)
            fj = f.parent / (f.name + '.json')
            fj.write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
            api.batch_bucket_files(repair.BUCKET, add=[(str(f), f'{RB.PREFIX}/{rel}'), (str(fj), f'{RB.PREFIX}/{rel}.json')])
            try:
                got = pl.read_parquet(_dl(api, f'{RB.PREFIX}/{rel}', WORK / 'check' / rel))
                out['readback'] = 'ok' if got.height == new.height else f'远端 {got.height} 行 ≠ {new.height}'
                first = got.group_by([c for c in ('date', 'expiration', 'strike', 'right') if c in got.columns]).agg(
                    pl.col('ms_of_day').min().alias('m0'))
                out['start_0930'] = int((first['m0'] <= 34_200_000).sum())
                out['contract_days'] = first.height
            except Exception as ex:  # noqa: BLE001
                out['readback'] = f'读回出错 {type(ex).__name__}'
            finally:
                (WORK / 'check' / rel).unlink(missing_ok=True)
                f.unlink(missing_ok=True)
        out['stat'] = dict(out['stat'])
        done[rel] = out
        st.setdefault('recs', []).extend({k: v for k, v in r.items() if k not in ('_df',)} for r in recs)
        _jsave(api, PROG, st)
    return dict(unfinished=False)


def run(api, client, log=print, deadline_s: float = 1500) -> dict:
    t0 = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    st = _jload(api, PROG, {})
    if not st.get('register'):
        st['register'] = register(api, log)
        _jsave(api, PROG, st)
    r = rebuild(api, client, log, st, t0 + deadline_s)
    done = st.get('done_rels', {})
    recs = st.get('recs', [])
    stat = defaultdict(int)
    for x in recs:
        s = x.get('status', '')
        stat[s.split('：')[0].split(' ')[0] if not s.startswith('相邻') else '相邻正常日一致率不够'] += 1
    reg = st['register']
    c = reg.get('check_107', {})
    ok_files = sum(1 for v in done.values() if v.get('readback') == 'ok')
    cd = sum(v.get('contract_days', 0) for v in done.values())
    s0930 = sum(v.get('start_0930', 0) for v in done.values())
    lines = ['### 漏登记的部分缺失补登记与 tick 还原 2026-12-22n', '',
             f"- 根因：补漏清单 gaps.json 只在 12-10 按当时的 .gaps.json 建过一次，之后新下文件的 .gaps.json 没人登记",
             f"- 补登记：bucket 上 {reg['files']} 个 .gaps.json、{reg['entries']} 条；清单原来没有的 {reg['added']} 条已加进去"
             f"（{json.dumps(reg['by_dataset'], ensure_ascii=False)}），清单现在 {reg['state']} 条",
             f"- 数据核查线程列的 107 个：在 .gaps.json 里找到 {c.get('in_gaps_files')}，现在都在清单里的 {c.get('registered_now')}"
             + (f"；没找到的 {c.get('missing')}" if c.get('missing') else ''),
             f"- tick 还原（含 12-22 第一批重做，开盘那一分钟照官方补上）：{len(done)} 个文件、{len(recs)} 条；"
             + '，'.join(f'{k} {v}' for k, v in sorted(stat.items(), key=lambda kv: -kv[1])),
             f"- 写进 rebuilt/ 的文件读回一致 {ok_files} 个；里面 {cd} 个合约·日，从 09:30 开始的 {s0930} 个",
             '- 官方文件没动；清单里的条目照旧每轮重试官方，补上了由补漏移出']
    if r.get('unfinished'):
        lines.append('- 还没做完，下一轮接着做')
    return dict(unfinished=r.get('unfinished', False), md='\n'.join(lines),
                results=dict(register=reg, done=done), elapsed=round(time.time() - t0))
