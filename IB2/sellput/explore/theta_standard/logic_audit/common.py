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
            if n == tries:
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


def fetch(paths, root: Path) -> dict[str, tuple[str, int, str]]:
    """下载一批文件到 root/<路径>；返回 {bucket 路径: (本地路径, 字节, 哈希)}，远端已不在的不在结果里。"""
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


def seal(src: Path, dst: Path):
    """仓库公开、行情是付费数据：结果文件用公钥加密后才当产物上传。"""
    subprocess.run(['openssl', 'cms', '-encrypt', '-binary', '-aes256', '-stream', '-outform', 'DER',
                    '-in', str(src), '-out', str(dst), str(HERE / 'pub.pem')], check=True)
