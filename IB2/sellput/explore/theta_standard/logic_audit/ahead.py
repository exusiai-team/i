"""边算边下：后台线程按检查顺序把后面要用的文件成批下好，检查不用等下载。限速按请求数算，成批下就只剩很少的请求。"""
import threading
import time
from pathlib import Path

import common as C


def chunks(units):
    """每个单元要读的文件，按 scan_a / scan_b 实际取用的顺序分段。"""
    for u in units:
        if u['stage'] == 'a':
            yield [p for p in u['files']]
            continue
        yield [p for p in u['files'] if p.get('role') == 'ref']
        for ym in sorted({p['a'] for p in u['files'] if p.get('role') != 'ref'}):
            yield [p for p in u['files'] if p.get('role') != 'ref' and p['a'] == ym]


class Ahead:
    def __init__(self, units, root, cap=9e9, group=2e9, nfiles=800):
        self.root, self.cap, self.group, self.nfiles = Path(root), cap, group, nfiles
        self.q = [c for c in chunks(units) if c]
        self.size = {p['path']: 0 if p.get('role') == 'ref' else p['size'] for c in self.q for p in c}   # 对照文件小、要留到单元查完，不占名额
        self.refs = {p['path'] for c in self.q for p in c if p.get('role') == 'ref'}
        self.cv = threading.Condition()
        self.got, self.err, self.held, self.batches, self.wait, self.last = {}, None, 0, 0, 0.0, []
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            i = 0
            while i < len(self.q):
                b, size = [], 0
                while i < len(self.q) and (not b or (size < self.group and len(b) + len(self.q[i]) <= self.nfiles)):
                    b += [p['path'] for p in self.q[i]]
                    size += sum(self.size[p['path']] for p in self.q[i])
                    i += 1
                with self.cv:
                    self.cv.wait_for(lambda: self.held <= 0 or self.held + size <= self.cap)
                    self.held += size
                g = C.fetch(b, self.root)
                with self.cv:
                    self.batches += 1
                    for p in b:
                        self.got[p] = g.get(p)
                    self.cv.notify_all()
        except Exception as e:  # noqa: BLE001
            with self.cv:
                self.err = e
                self.cv.notify_all()

    def _free(self, paths):
        """用完的文件：删本地，放出位置给后面的。"""
        for p in paths:
            if p in self.got:
                del self.got[p]
                self.held -= self.size[p]
                (self.root / p).unlink(missing_ok=True)
        self.cv.notify_all()

    def get(self, paths):
        paths, t = list(paths), time.time()
        with self.cv:
            self._free(self.last)            # 来取下一段，说明上一段（上一个月）已经查完
            self.last = [p for p in paths if p not in self.refs]
            self.cv.wait_for(lambda: self.err or all(p in self.got for p in paths))
            self.wait += time.time() - t
            if self.err:
                raise self.err
            return {p: self.got[p] for p in paths if self.got[p]}

    def done(self, unit):
        with self.cv:
            self._free([p['path'] for p in unit['files']])
            self.last = []
