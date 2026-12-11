"""远端 bucket parquet 的 Range 读取：先解析一次跳转得到直链，之后 Range 直接打直链；可预取若干字节段。"""
import io
from huggingface_hub.utils import build_hf_headers, get_session
BUCKET = 'silverwolf-x/i'
_h = None
def url(path): return f'https://huggingface.co/buckets/{BUCKET}/resolve/{path}'
def _get(u, a, b, auth):
    global _h
    _h = _h or build_hf_headers()
    last = None
    for k in range(5):
        try:
            r = get_session().get(u, headers={**(_h if auth else {}), 'Range': f'bytes={a}-{b}'}, follow_redirects=True, timeout=120)
            r.raise_for_status()
            if len(r.content) != b - a + 1: raise IOError(f'short read {len(r.content)} != {b-a+1}')
            return r
        except Exception as e:
            last = e
    raise last
class RangeFile(io.RawIOBase):
    def __init__(self, path, size):
        self.path, self.size, self.pos, self.nreq = path, size, 0, 1
        n = min(size, 262144)
        r = _get(url(path), size - n, size - 1, True)
        self.direct = str(r.url) if str(r.url) != url(path) else None
        self.segs = [(size - n, r.content)]
    def fetch(self, a, b):
        u, auth = (self.direct, False) if self.direct else (url(self.path), True)
        try:
            d = _get(u, a, b, auth).content
        except Exception:
            d = _get(url(self.path), a, b, True).content
        self.nreq += 1
        self.segs.append((a, d)); return d
    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos
    def seek(self, o, w=0):
        self.pos = o if w == 0 else (self.pos + o if w == 1 else self.size + o); return self.pos
    def read(self, n=-1):
        end = self.size if n is None or n < 0 else min(self.size, self.pos + n)
        for a, d in self.segs:
            if a <= self.pos and end <= a + len(d):
                out = d[self.pos - a: end - a]; break
        else:
            out = self.fetch(self.pos, end - 1)
        self.pos += len(out); return out
    def readinto(self, b):
        d = self.read(len(b)); b[:len(d)] = d; return len(d)
