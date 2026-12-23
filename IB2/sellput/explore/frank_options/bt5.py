"""他写过的四笔：那几天我们的规则选了哪个中心、做没做。只打印中心和是否满足条件。"""
import sys

import events as E  # noqa: F401
import fly as F
from bt1 import p
from lib import hm


def fly():
    f = F.Fly()
    for T, K in ((20251231, 6850.0), (20260102, 6900.0), (20260120, 6850.0), (20260911, 7665.0)):
        d = f.prev.get(T)
        S = f.fwd.get((d, hm(15, 45), T))
        n = f.net(d, S)
        v = f.vix.get(f.prev.get(d))
        p('四笔对照', T, '他的中心', K, '我们的中心', f.center(d, T, S), '只看当天到期', f.center(d, T, S, src='exp'), '现价', round(S), '翻转位上方', n is not None and n > 0, 'VIX<20', v < 20, '大消息', T in F.EV,
          '实际做了', [(t['K'], round(t['ret'], 2)) for t in f.run(a=T, b=T)[0]])


if __name__ == '__main__' and sys.argv[1] == 'fly':
    fly()
