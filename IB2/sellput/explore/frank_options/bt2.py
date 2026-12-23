"""补充：不改规则，只看费用估算影响多大、要成交到多好才不亏、最差的一段在哪、画图用的月末净值。只打印汇总。"""
import sys

import numpy as np

import bt1 as B1
import fly as F
import put as P
from bt1 import W6, W7, frow, p


def mon(name, da, days):
    e, m = 1.0, {}
    for d in days:
        e *= 1 + da.get(d, 0.0)
        m[d // 100] = e
    p('净值', name, ' '.join(f'{k}:{v:.4f}' for k, v in m.items()))


def dd(name, da, days):
    e = pk = 1.0
    pd = days[0]
    w = (0.0, None, None)
    for d in days:
        e *= 1 + da.get(d, 0.0)
        if e > pk:
            pk, pd = e, d
        w = min(w, (e / pk - 1, pd, d), key=lambda x: x[0])
    p('最大回撤段', name, f'{w[0]:.2%}', w[1], '→', w[2])


def fly():
    f = F.Fly()
    for a, b in ((20200101, 20261031), (20160101, 20191231)):
        days = [d for d in f.days if a <= d <= b]
        p('====', a, b)
        kw = dict(a=a, b=b)
        for x in (1.0, 0.75, 0.5, 0.25):
            frow(f'价差付 {x:.0%}', f.run(fill=x, **kw)[0], days)
        o = f.fee
        for fee in (0.0, 1.0):
            f.fee = fee
            for x in (1.0, 0.5, 0.25):
                frow(f'第三方费 {fee:.2f} 价差付 {x:.0%}', f.run(fill=x, **kw)[0], days)
        f.fee = o
        for x, nm in ((1.0, '全价差'), (0.5, '半价差'), (0.0, '中间价')):
            tr = f.run(fill=x, **kw)[0]
            da = {t['d']: W6 * t['ret'] for t in tr}
            mon('蝶式 ' + nm, da, days)
            dd('蝶式 ' + nm, da, days)
        tr = f.run(**kw)[0]
        p('全亏笔数', sum(t['pay'] == 0 and t['sold'] == 0 for t in tr), '共', len(tr))
        p('结算复核', [(t['d'], t['K'], t['w'], round(t['deb'], 2), round(t['ST'], 1), round(t['pay'], 1), round(t['ret'], 2)) for t in sorted(tr, key=lambda t: -t['ret'])[:3]])


def put():
    q = P.Put('QQQ')
    for a, b in ((20200101, 20261031), (20160101, 20191231)):
        days = [d for d in q.days if a <= d <= b]
        p('====', a, b)
        for nm, k in (('止损版', {}), ('他的版本', dict(stop=None)), ('每周都卖 他的版本', dict(trig=False, stop=None))):
            _, da = q.run(a=a, b=b, **k)
            da = {d: W7 * x for d, x in da.items()}
            mon('QQQ ' + nm, da, days)
            dd('QQQ ' + nm, da, days)
        i0, i1 = q.ix[days[0]], q.ix[days[-1]]
        bh = {q.all[i]: W7 * (q.arr[i] / q.arr[i - 1] - 1) for i in range(i0 + 1, i1 + 1)}
        mon('QQQ 用一成资金拿着', bh, days)
        dd('QQQ 用一成资金拿着', bh, days)
        from lib import curve
        c = curve(bh, days)
        p('用一成资金拿着', f"总={c['tot']:+.2%} 夏普={c['sharpe']:+.2f} 回撤={c['mdd']:.2%}")


if __name__ == '__main__':
    {'fly': fly, 'QQQ': put}.get(sys.argv[1], lambda: None)()
_ = np, B1
