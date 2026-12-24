"""逻辑核查的公共部分：只读访问 bucket silverwolf-x/i（只用列目录、查路径信息、下载三种调用，没有任何写、删、改）。"""
from __future__ import annotations

import os
import random
import re
import subprocess
import time
from pathlib import Path

BUCKET = 'silverwolf-x/i'
HERE = Path(__file__).resolve().parent
_API = None


def api():
    global _API
    if _API is None:
        os.environ.setdefault('HF_HUB_DISABLE_PROGRESS_BARS', '1')
        from huggingface_hub import HfApi
        _API = HfApi()
    return _API


def retry(call, what='HF', tries=6):
    """遇限流等一个 5 分钟窗口再试（下载队列也用同一账户的配额，不抢）；其它网络错误短等重试。"""
    for n in range(1, tries + 1):
        try:
            return call()
        except Exception as e:  # noqa: BLE001
            t = f'{type(e).__name__} {e}'
            limited = bool(re.search(r'429|Too Many Requests|[Rr]ate limit', t))
            if n == tries or ('404' in t and 'econstruction' in t):   # 内容已被换掉或删掉：再试也没用，马上改按路径
                raise
            wait = 300 + random.uniform(5, 60) if limited else 10 * n + random.uniform(0, 10)
            print(f'{what} 第 {n} 次失败（{t[:160]}），等 {wait:.0f}s', flush=True)
            time.sleep(wait)


def listing(prefix=None):
    """递归列目录 → [(路径, 字节, xet_hash, 上传时间)]。"""
    def once():
        out = []
        for it in api().list_bucket_tree(BUCKET, prefix=prefix, recursive=True):
            if getattr(it, 'type', 'file') == 'file':
                out.append((it.path, int(it.size or 0), getattr(it, 'xet_hash', '') or '',
                            str(getattr(it, 'uploaded_at', None) or getattr(it, 'mtime', None) or '')[:19]))
        return out
    return retry(once, '列目录')


KNOWN: dict[str, tuple[int, str]] = {}   # 路径 → (字节, 内容哈希)，来自已经列好的清单；有了它，下载前不用再逐批查一次路径信息


def use_listing(tsv):
    """读 plan/listing.tsv。之后 fetch 对清单里的文件直接按哈希下载：每批只有 1 次取令牌，没有路径查询。"""
    for ln in open(tsv):
        p, s, h, _ = ln.rstrip('\n').split('\t')
        if p != 'path' and h:
            KNOWN[p] = (int(s), h)


def _quiet_meta(a):
    """同一个 bucket 的取令牌地址都一样，只查一次。"""
    if not getattr(a, '_meta_cached', None):
        real, box = a.get_bucket_file_metadata, {}

        def once(bucket, path, **k):
            if bucket not in box:
                box[bucket] = real(bucket, path, **k)
            return box[bucket]
        a.get_bucket_file_metadata = once
        a._meta_cached = True
    return a


def fetch(paths, root: Path) -> dict[str, tuple[str, int, str]]:
    """下载一批文件到 root/<路径>；返回 {bucket 路径: (本地路径, 字节, 哈希)}，远端已不在的不在结果里。"""
    paths = list(paths)
    if paths and all(p in KNOWN for p in paths):
        from huggingface_hub._buckets import BucketFile
        pairs = []
        for p in paths:
            q = Path(root) / p
            q.parent.mkdir(parents=True, exist_ok=True)
            pairs.append((BucketFile(type='file', path=p, size=KNOWN[p][0], xetHash=KNOWN[p][1]), str(q)))
        try:
            retry(lambda: _quiet_meta(api()).download_bucket_files(BUCKET, pairs), f'按哈希下载 {len(paths)} 个')
            if all(Path(d).stat().st_size == int(f.size) for f, d in pairs):
                return {f.path: (d, int(f.size), f.xet_hash) for f, d in pairs}
        except Exception as e:  # noqa: BLE001
            print(f'按哈希下载失败（{type(e).__name__} {str(e)[:120]}），改按路径', flush=True)
    return fetch_path(paths, root)


def fetch_path(paths, root: Path) -> dict[str, tuple[str, int, str]]:
    root = Path(root)
    paths = list(paths)
    if not paths:
        return {}

    def once():
        info = {i.path: i for i in api().get_bucket_paths_info(BUCKET, paths)}
        pairs = []
        for p in paths:
            if p in info:
                q = root / p
                q.parent.mkdir(parents=True, exist_ok=True)
                pairs.append((info[p], str(q)))
        if pairs:
            api().download_bucket_files(BUCKET, pairs)
        return {i.path: (d, int(i.size or 0), i.xet_hash or '') for i, d in pairs}
    return retry(once, f'下载 {len(paths)} 个')


# ---------------------------------------------------------------- 文件名

_NAME = re.compile(r'(?P<kind>eod|oi|greekseod|quote_1m|greeks1_1m|tq|quoteb_1s)(?P<rest>(?:_.*?)?)_(?P<a>\d{6})(?:-(?P<b>\d{6}))?')


def parse(path: str):
    """bucket 路径 → dict(root 顶层, ds, sym, kind, spec, dte, a, b, ext, win)；不是 thetadl 命名的返回 None。"""
    m = re.search(r'(?P<root>.*?)(?P<ds>[a-z0-9_]+)/underlying=(?P<sym>[^/]+)/(?:.*/)?(?P<name>[^/]+)$', path)
    if not m:
        return None
    name, sym = m['name'], m['sym']
    if not name.startswith(sym + '_'):
        return None
    stem, ext = name[len(sym) + 1:], ''
    for e in ('.gaps.json', '.parquet', '.nodata', '.json'):
        if stem.endswith(e):
            stem, ext = stem[:-len(e)], e[1:]
            break
    n = _NAME.fullmatch(stem)
    if not n:
        return None
    spec = n['kind'] + (n['rest'] or '')
    d = re.search(r'_dte(\d+|None)', spec)
    w = re.search(r'_(\d{4})-(\d{4})', spec)
    a = int(n['a'])
    return dict(root=m['root'], ds=m['ds'], sym=sym, kind=n['kind'], spec=spec, a=a, b=int(n['b'] or a), ext=ext,
                dte=None if not d or d[1] == 'None' else int(d[1]), alldte=bool(d and d[1] == 'None'),
                win=(w[1], w[2]) if w else None)


def rank(p):
    """同一类里规格的宽窄：dte 大、时间窗宽的在前。"""
    return (10 ** 6 if p['alldte'] else (p['dte'] or 0), int(p['win'][1]) - int(p['win'][0]) if p['win'] else 0)


def mark_covered(ps):
    """同一规格里区间被别的文件完全盖住的（合并成年文件后留下的月文件）标 cover=盖住它的路径；其余是主文件。"""
    by = {}
    for p in ps:
        by.setdefault((p['root'], p['sym'], p['spec']), []).append(p)
    for xs in by.values():
        for p in xs:
            p['cover'] = None
            for q in xs:
                if q is not p and q['a'] <= p['a'] and p['b'] <= q['b'] and (q['a'], q['b']) != (p['a'], p['b']):
                    p['cover'] = q['path']
                    break
    return ps
