"""纯云端逐文件读出交易日与每日行数：HTTP/2 单连接多路复用（asyncio + httpx），每文件 1 次尾请求拿元数据，
只对"中间夹着交易日"的跨天行组再并发取 date 列块。可续跑（days.jsonl 里无错、且不是本机读出的跳过）。
复杂度：请求数 = 文件数 + 需读的跨天行组数；内存 O(在途请求 × 块大小)。"""
import asyncio, bisect, io, json, os, sys, time
import httpx, pyarrow.parquet as pq
import exchange_calendars as xc
from huggingface_hub.utils import build_hf_headers
BUCKET = 'silverwolf-x/i'
DS = ('option_quote_1m', 'option_trade_quote', 'option_quoteb_1s', 'option_eod', 'option_oi', 'option_greeks1_1m')
SESS = sorted(int(d.strftime('%Y%m%d')) for d in xc.get_calendar('XNYS', start='2015-12-01', end='2026-12-31').sessions)
def interior(a, b):
    i = bisect.bisect_right(SESS, a); return i < len(SESS) and SESS[i] < b
H = build_hf_headers()
class Segs(io.RawIOBase):
    """只读已取回字节段的文件对象（pyarrow 解析用）。"""
    def __init__(s, size, segs):
        s.size, s.pos = size, 0
        s.segs = []                       # 排序后把重叠段并成不相交段，读时二分只需看一个候选：O(log 段数)
        for a, d in sorted(segs, key=lambda t: t[0]):
            if s.segs and a <= s.segs[-1][0] + len(s.segs[-1][1]):
                pa, pd = s.segs[-1]
                if a + len(d) > pa + len(pd): s.segs[-1] = (pa, pd + d[pa + len(pd) - a:])
            else:
                s.segs.append((a, d))
        s.starts = [a for a, _ in s.segs]
    def seekable(s): return True
    def readable(s): return True
    def tell(s): return s.pos
    def seek(s, o, w=0): s.pos = o if w == 0 else (s.pos + o if w == 1 else s.size + o); return s.pos
    def read(s, n=-1):
        end = s.size if n is None or n < 0 else min(s.size, s.pos + n)
        i = bisect.bisect_right(s.starts, s.pos) - 1
        if i >= 0:
            a, d = s.segs[i]
            if a <= s.pos < a + len(d):            # 读超出段尾（pyarrow 按 64K 预读页头）就截短返回，段内字节够解析
                out = d[s.pos - a:min(end, a + len(d)) - a]; s.pos += len(out); return out
        raise IOError(f'未取回的字节段 {s.pos}-{end}')
    def readinto(s, b):
        d = s.read(len(b)); b[:len(d)] = d; return len(d)
class Bucket:
    """令牌桶：huggingface.co 的 resolve 有速率上限（429），每个文件必经一次，这里限速而不是撞墙后退避。"""
    def __init__(s, rate): s.rate, s.t, s.lock = rate, time.monotonic(), asyncio.Lock()
    async def take(s):
        async with s.lock:
            now = time.monotonic(); s.t = max(s.t + 1 / s.rate, now)
            wait = s.t - now
        if wait > 0: await asyncio.sleep(wait)
RES = None
async def rng(cl, sem, u, a, b, auth, path=None):
    """auth=True 走 resolve（限速）；直链 400/403（签名过期）时回到 resolve 重取。429 按 Retry-After 等。"""
    last = None
    for k in range(8):
        if auth: await RES.take()
        async with sem:
            try:
                r = await cl.get(u, headers={**(H if auth else {}), 'Range': f'bytes={a}-{b}'})
                if r.status_code == 429:
                    ra = float(r.headers.get('retry-after') or 30); last = IOError(f'429 retry-after {ra}')
                    await asyncio.sleep(ra); continue
                if not auth and r.status_code in (400, 403) and path:
                    u, auth = f'https://huggingface.co/buckets/{BUCKET}/resolve/{path}', True; last = IOError(f'direct {r.status_code}'); continue
                r.raise_for_status()
                if len(r.content) != b - a + 1: raise IOError(f'short {len(r.content)}')
                return r
            except Exception as e:
                last = e
        await asyncio.sleep(0.5 * 2 ** min(k, 5))
    raise last
async def one(cl, sem, x):
    p, size = x['path'], x['size']
    u = f'https://huggingface.co/buckets/{BUCKET}/resolve/{p}'
    n = min(size, 262144)
    r = await rng(cl, sem, u, size - n, size - 1, True)
    direct = str(r.url); segs = [(size - n, r.content)]
    need_tail = int.from_bytes(r.content[-8:-4], 'little') + 8
    if need_tail > n:
        r2 = await rng(cl, sem, direct, size - need_tail, size - 1, False, p); segs.append((size - need_tail, r2.content))
    pf = pq.ParquetFile(Segs(size, segs)); m = pf.metadata
    names = m.schema.names
    if 'date' not in names: return {**x, 'err': 'no date col'}
    ci = names.index('date'); cnt = {}; unk = set(); need = []
    for i in range(m.num_row_groups):
        rg = m.row_group(i); st = rg.column(ci).statistics
        a, b = int(st.min), int(st.max)
        if a == b: cnt[a] = cnt.get(a, 0) + rg.num_rows
        elif not interior(a, b): unk |= {a, b}          # 两天相邻：日子确定，行数不拆
        else: need.append(i)
    req = 1 + (need_tail > n)
    if need:
        spans = []
        for i in need:
            c = m.row_group(i).column(ci)
            a = c.dictionary_page_offset if c.has_dictionary_page and c.dictionary_page_offset else c.data_page_offset
            spans.append((a, a + c.total_compressed_size - 1))
        rs = await asyncio.gather(*(rng(cl, sem, direct, a, b, False, p) for a, b in spans))
        segs += [(a, r.content) for (a, _), r in zip(spans, rs)]; req += len(spans)
        pf = pq.ParquetFile(Segs(size, segs))
        for i in need:
            vc = pf.read_row_group(i, columns=['date']).column(0).value_counts()
            for v in vc.to_pylist():
                cnt[int(v['values'])] = cnt.get(int(v['values']), 0) + v['counts']
    days = sorted(set(cnt) | unk)
    return {**x, 'rows': m.num_rows, 'days': days, 'cnt': {str(k): v for k, v in cnt.items()}, 'req': req}
async def main(conc):
    L = json.load(open('listing.json', encoding='utf-8'))
    done = {}; seen = set()
    if os.path.exists('days.jsonl'):
        for l in open('days.jsonl', encoding='utf-8'):
            r = json.loads(l); seen.add(r['path'])
            # 已读出的不再读；EOD / OI / Greeks 的每日行数用不上（判部分缺日只看盘中报价），没有 cnt 也不重读，省 resolve 配额
            if not r.get('err') and ('cnt' in r or r['path'].split('/')[1] in ('option_eod', 'option_oi', 'option_greeks1_1m')): done[r['path']] = r['size']
    todo = sorted([x for x in L if x['path'].endswith('.parquet') and x['path'].split('/')[1] in DS and x['size'] > 0 and done.get(x['path']) != x['size']], key=lambda x: x['path'] in seen)   # 从没读过的先读
    print(f'todo {len(todo)}', flush=True)
    t0 = time.time(); n = err = 0
    sem = asyncio.Semaphore(conc)
    global RES; RES = Bucket(float(sys.argv[2]) if len(sys.argv) > 2 else 15)
    lim = httpx.Limits(max_connections=8, max_keepalive_connections=8)
    async with httpx.AsyncClient(http2=True, limits=lim, timeout=httpx.Timeout(120), follow_redirects=True) as cl:
        out = open('days.jsonl', 'a', encoding='utf-8')
        q = asyncio.Queue()
        for x in todo: q.put_nowait(x)
        async def worker():
            nonlocal n, err
            while not q.empty():
                x = q.get_nowait()
                try: r = await one(cl, sem, x)
                except Exception as e: r = {**x, 'err': f'{type(e).__name__}: {str(e)[:200]}'}
                if r.get('err'): err += 1
                out.write(json.dumps(r) + '\n'); n += 1
                if n % 200 == 0:
                    out.flush(); print(f'{n}/{len(todo)} err {err} {time.time()-t0:.0f}s {n/(time.time()-t0):.1f}/s', flush=True)
        await asyncio.gather(*(worker() for _ in range(conc)))
        out.close()
    print(f'DONE {n} err {err} {time.time()-t0:.0f}s', flush=True)
asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 64))
