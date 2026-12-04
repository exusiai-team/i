"""ThetaData 线路与请求切法测速（issue #10，下载机 DESKTOP-4KEIUAR 上跑；占 ThetaData 会话，下载队列必须先停）。
python -B IB2/download/probe_nodes.py [--top 8] [--skip-ab] [--out temp/probe_nodes.json]

下载机的网络由 Sparkle（mihomo，TUN）接管：thetadata 的流量走「默认代理」组。本脚本经 mihomo 的控制管道
（Sparkle 启动 mihomo 时的 -ext-ctl-pipe）临时切这个组，结束时（含出错、Ctrl-C）恢复原来的选择。切组期间
下载机上其它走「默认代理」的流量也会跟着换节点，约 3–5 分钟。

1. 粗筛（不占会话）：mihomo 对「手动选择」组里每个节点并发测 1 次到 mdds-01.thetadata.us 的 HTTPS 延迟（3 s 超时）。
2. 实测：延迟最低的前 --top 个节点、延迟最低的 2 个美国节点、原来的节点与直连（经「手动选择」选直连出口），逐个切过去、新建 SDK 客户端，跑同一种请求——
   1 秒报价带的逐行权价请求（call+put 一个请求），每个节点用不同的交易日（避开服务端缓存）、ATM 附近 12 个合约、
   4 并发、限时 25 s。记每次耗时 p50 / p90、千行/秒、失败数。
3. A/B（在实测最快的节点上）：同一种数据的两种切法，各用一个没请求过的交易日：
   A 逐行权价 4 并发（thetadl 现行，限时 60 s，按完成比例外推整天）；B 每个到期日一个请求，strike='*' + strike_range=n（n 取覆盖 ±band% 的档数），
   3 个到期日并发。比墙钟、千行/秒，并核对 B 返回的行权价是否覆盖 A 的带。
"""
from __future__ import annotations

import argparse
import gc
import json
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tdxclient  # noqa: E402
import thetadl as T  # noqa: E402
from paths import ENV, IB2  # noqa: E402

TARGET = 'https://mdds-01.thetadata.us/'
ENTRY, POOL, DIRECT_GROUP = '默认代理', '手动选择', '直连'
SYM, P = 'QQQ', {'max_dte': 10, 'band': 5, 'nexp': 3, 'interval': '1s', 'start': '0930', 'end': '1615'}
NODE_CALLS, NODE_LIMIT, AB_LIMIT = 12, 25, 60
# 每个节点 / 每种切法用不同的交易日（2025 年的周三，此前的测速没用过），避开服务端缓存
DAYS = [date(2025, 1, 8) + timedelta(weeks=i) for i in range(20)]   # 2024-07-10 起的 6 周已在 12-01 第一次跑时用过


# ------------------------------------------------------------------ mihomo 控制管道

def pipe_name() -> str:
    out = subprocess.run(['wmic', 'process', 'where', "name='mihomo.exe'", 'get', 'CommandLine'],
                         capture_output=True, text=True, errors='replace').stdout
    if 'ext-ctl-pipe' not in out:
        raise SystemExit('找不到 mihomo 的 -ext-ctl-pipe（Sparkle 没开？）')
    return out[out.index('ext-ctl-pipe') + len('ext-ctl-pipe'):].split()[0]


def api(method: str, path: str, body=None, tries: int = 20):
    """经命名管道发一个 HTTP/1.1 请求（Connection: close），返回 (状态码, 解析后的 JSON 或 None)。管道忙就重试。"""
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else b''
    req = (f'{method} {path} HTTP/1.1\r\nHost: mihomo\r\nConnection: close\r\nContent-Type: application/json\r\n'
           f'Content-Length: {len(data)}\r\n\r\n').encode() + data
    name = pipe_name()
    for i in range(tries):
        try:
            with open(name, 'r+b', buffering=0) as f:
                f.write(req)
                chunks = []
                while True:
                    try:
                        b = f.read(1 << 16)
                    except OSError:
                        break
                    if not b:
                        break
                    chunks.append(b)
            break
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(0.2)
    head, _, body_b = b''.join(chunks).partition(b'\r\n\r\n')
    if b'transfer-encoding: chunked' in head.lower():
        out = b''
        while body_b:
            n, _, rest = body_b.partition(b'\r\n')
            size = int(n, 16)
            if size == 0:
                break
            out, body_b = out + rest[:size], rest[size + 2:]
        body_b = out
    code = int(head.split(b' ', 2)[1])
    return code, (json.loads(body_b) if body_b.strip() else None)


def q(name: str) -> str:
    return urllib.parse.quote(name, safe='')


def select(group: str, node: str):
    code, _ = api('PUT', f'/proxies/{q(group)}', {'name': node})
    if code >= 300:
        raise RuntimeError(f'切 {group} → {node} 失败：HTTP {code}')


def drop_theta_connections():
    """切节点后关掉还挂在旧节点上的 thetadata 连接，新客户端一定走新节点。"""
    _, d = api('GET', '/connections')
    for c in (d or {}).get('connections') or []:
        if 'thetadata' in (c['metadata'].get('host') or ''):
            api('DELETE', f"/connections/{c['id']}")


def screen(pool: list[str]) -> dict[str, float]:
    """mihomo 组延迟：整组并发测一次（毫秒；超时记 inf）。"""
    runs: dict[str, list[float]] = {n: [] for n in pool}
    for _ in range(1):
        _, d = api('GET', f'/group/{q(POOL)}/delay?url={q(TARGET)}&timeout=3000')
        for n in pool:
            runs[n].append(float((d or {}).get(n) or 'inf'))
    return {n: statistics.median(v) for n, v in runs.items()}


# ------------------------------------------------------------------ SDK 实测

def timed(calls, conc: int, limit: float) -> dict:
    """calls: [无参函数 → DataFrame]；conc 并发，limit 秒后不再发新的（在途的照常收完再计）。"""
    times, rows, errs, lock, start = [], [0], [], threading.Lock(), time.monotonic()

    def one(fn):
        if time.monotonic() - start > limit:
            return
        t = time.monotonic()
        try:
            n = fn().height
        except Exception as e:  # noqa: BLE001  测速：任何失败都只计数
            n = 0
            with lock:
                errs.append(f'{type(e).__name__}: {str(e)[:80]}')
        with lock:
            times.append(time.monotonic() - t)
            rows[0] += n
    with ThreadPoolExecutor(conc) as pool:
        wait([pool.submit(one, fn) for fn in calls])
    wall = time.monotonic() - start
    qs = statistics.quantiles(times, n=10) if len(times) > 1 else times * 9
    return {'calls': len(times), 'planned': len(calls), 'wall': wall, 'rows': rows[0],
            'p50': statistics.median(times) if times else None, 'p90': qs[8] if times else None,
            'krows_s': rows[0] / wall / 1e3 if wall else 0, 'fails': len(errs), 'err': errs[:3]}


def quote(c, d, e, k=None, strike_range=None):
    kw = dict(symbol=SYM, expiration=e, right='both', date=d, interval=P['interval'],
              start_time=T._hms(P['start']), end_time=T._hms(P['end']))
    if k is not None:
        kw['strike'] = f'{k:.3f}'
    if strike_range is not None:
        kw['strike_range'] = strike_range
    return c.option_history_quote(**kw)


def near_atm(cs, n):
    """各到期日都取 ATM 附近，合计 n 个（band 合约按行权价排好，中间就是 ATM 附近）。"""
    out, exps = [], sorted({e for e, _ in cs})
    for e in exps:
        ks = [x for x in cs if x[0] == e]
        m, h = len(ks) // 2, n // len(exps) // 2
        out += ks[max(0, m - h):m + h]
    return out[:n]


def node_run(day: date) -> dict:
    c = tdxclient.Client(ENV, slots=4)
    try:
        cs = near_atm(T._band_contracts(c, SYM, day, P), NODE_CALLS)      # 列合约一次 EOD，不计时
        r = timed([lambda e=e, k=k: quote(c, day, e, k) for e, k in cs], 4, NODE_LIMIT)
        r['day'] = day.isoformat()
        return r
    finally:
        gc.collect()


def ab_run(day_a: date, day_b: date) -> dict:
    c = tdxclient.Client(ENV, slots=4)
    try:
        ca = T._band_contracts(c, SYM, day_a, P)
        a = timed([lambda e=e, k=k: quote(c, day_a, e, k) for e, k in ca], 4, AB_LIMIT)
        a.update(day=day_a.isoformat(), contracts=len(ca))
        cb = T._band_contracts(c, SYM, day_b, P)
        exps = sorted({e for e, _ in cb})
        # strike_range=n：现价上下各 n 档；取能覆盖 band 的档数（各到期日 band 内行权价数的一半，再加 2 档余量）
        n = max(len([k for e2, k in cb if e2 == e]) for e in exps) // 2 + 2
        got: dict = {}

        def one_exp(e):
            df = quote(c, day_b, e, strike_range=n)
            got[e] = set(df['strike'].cast(float).round(3).to_list()) if df.height else set()
            return df
        b = timed([lambda e=e: one_exp(e) for e in exps], len(exps), AB_LIMIT)
        miss = [(e.isoformat(), k) for e, k in cb if round(k, 3) not in got.get(e, set())]
        extra = sum(len(got.get(e, set())) for e in exps) - len(cb)
        b.update(day=day_b.isoformat(), contracts=len(cb), strike_range=n, band_missing=len(miss),
                 missing_sample=miss[:6], extra_strikes=extra)
        return {'A_per_strike': a, 'B_strike_range': b}
    finally:
        gc.collect()


# ------------------------------------------------------------------ 主流程

def fmt(r: dict) -> str:
    if not r or r.get('p50') is None:
        return f"失败 {r.get('err') if r else ''}"
    return (f"p50 {r['p50']:.2f}s p90 {r['p90']:.2f}s · {r['krows_s']:.0f} 千行/s · {r['calls']}/{r['planned']} 次"
            f" · 失败 {r['fails']} · 墙钟 {r['wall']:.0f}s")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--top', type=int, default=8, help='粗筛后实测的节点数')
    ap.add_argument('--skip-ab', action='store_true', help='不做 A/B 切法对比')
    ap.add_argument('--out', default=str(IB2 / 'temp' / 'probe_nodes.json'))
    a = ap.parse_args(argv)
    _, proxies = api('GET', '/proxies')
    proxies = proxies['proxies']
    orig = {g: proxies[g]['now'] for g in (ENTRY, POOL)}
    groups = {k for k, v in proxies.items() if v.get('type') not in (None, 'Direct', 'Reject', 'Pass') and 'all' in v}
    pool = [n for n in proxies[POOL]['all'] if n not in groups and proxies.get(n, {}).get('type') not in
            ('Direct', 'Reject', 'RejectDrop', 'Pass', 'Compatible')]
    cur = orig[ENTRY]
    while cur in groups:                     # 默认代理 → 美国 → 节点：顺着组找到实际节点
        cur = proxies[cur]['now']
    print(f'原来：{ENTRY} → {orig[ENTRY]}（实际节点 {cur}）；{POOL} → {orig[POOL]}；候选 {len(pool)} 个', flush=True)
    result = {'orig': orig, 'orig_node': cur}
    try:
        t0 = time.monotonic()
        delay = screen(pool)
        ranked = sorted(pool, key=lambda n: delay[n])
        result['delay_ms'] = {n: delay[n] for n in ranked}
        print(f'== 粗筛（{time.monotonic() - t0:.0f}s，到 mdds-01 的 HTTPS 延迟中位数，前 15）', flush=True)
        for n in ranked[:15]:
            print(f'  {delay[n]:6.0f} ms  {n}', flush=True)
        print(f'  原节点 {cur}：{delay.get(cur, float("nan")):.0f} ms', flush=True)
        picks = [n for n in ranked[:a.top] if delay[n] < float('inf')]
        us = [n for n in ranked if ('美国' in n or 'US' in n) and delay[n] < float('inf') and n not in picks][:2]
        picks += us + ([cur] if cur in pool and cur not in picks + us else [])
        direct = proxies[DIRECT_GROUP]['now']          # 「默认代理」里没有直连：经「手动选择」选直连出口
        if direct in proxies[POOL]['all']:
            picks.append(direct)
        else:
            print(f'跳过直连：{direct} 不在 {POOL} 里', flush=True)
        runs, days = {}, iter(DAYS)
        print('== 实测（逐行权价 1s，4 并发，各用一个没请求过的交易日）', flush=True)
        for label in picks:
            select(ENTRY, POOL)
            select(POOL, label)
            drop_theta_connections()
            time.sleep(1)
            try:
                r = node_run(next(days))
            except Exception as e:  # noqa: BLE001  某个节点连不上就记失败，接着测下一个
                r = {'p50': None, 'err': [f'{type(e).__name__}: {str(e)[:120]}']}
            runs[label] = r
            print(f'  {label}：{fmt(r)}', flush=True)
        result['runs'] = runs
        ok = {n: r for n, r in runs.items() if r.get('p50') is not None and not r['fails']} or \
             {n: r for n, r in runs.items() if r.get('p50') is not None}
        best = max(ok, key=lambda n: ok[n]['krows_s']) if ok else None
        result['best'] = best
        print(f'== 最快：{best}', flush=True)
        if best and not a.skip_ab:
            select(ENTRY, POOL)
            select(POOL, best)
            drop_theta_connections()
            ab = ab_run(next(days), next(days))
            result['ab'] = ab
            print(f"== A 逐行权价 4 并发（{ab['A_per_strike']['day']}，{ab['A_per_strike']['contracts']} 个合约）："
                  f"{fmt(ab['A_per_strike'])}", flush=True)
            b = ab['B_strike_range']
            print(f"== B strike_range={b['strike_range']} 每到期日一请求（{b['day']}，带内 {b['contracts']} 个合约）："
                  f"{fmt(b)} · 带内缺 {b['band_missing']} 个 · 多出 {b['extra_strikes']} 个行权价", flush=True)
    finally:
        select(POOL, orig[POOL])
        select(ENTRY, orig[ENTRY])
        drop_theta_connections()
        print(f'已恢复：{ENTRY} → {orig[ENTRY]}，{POOL} → {orig[POOL]}', flush=True)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
        print(f'明细：{a.out}', flush=True)
    return 0


if __name__ == '__main__':
    rc = main()
    sys.stdout.flush()
    import os
    os._exit(rc)          # SDK 若还有在途的流，不等它
