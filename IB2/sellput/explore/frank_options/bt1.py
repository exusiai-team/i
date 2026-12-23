"""主检验 2020-01 → 2026-10（2016-19 不看）。规则在结果出来之前定死，见 PR 说明。只打印汇总。"""
import sys

import numpy as np

import fly as F
import put as P
from lib import boot, by_year, curve, hm, tstat

W6, W7 = 0.0025, 0.10
A, B = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (20200101, 20261031)


def p(*a):
    print('R|', *a, flush=True)


def frow(name, tr, days):
    if not tr:
        p(name, 'n=0')
        return
    r = [t['ret'] for t in tr]
    c = curve({t['d']: W6 * t['ret'] for t in tr}, days)
    lo, hi = boot(r)
    p(f"{name:<34} n={len(r):4d} 命中={np.mean([t['hit'] for t in tr]):.3f} 赚={np.mean([x > 0 for x in r]):.3f} 成本点={np.mean([t['deb'] for t in tr]):.2f} "
      f"均值={np.mean(r):+.3f} t={tstat(r):+.2f} 区间=[{lo:+.3f},{hi:+.3f}] 点数={np.mean([t['pnl'] for t in tr]):+.3f} 总={c['tot']:+.3%} 夏普={c['sharpe']:+.2f} 回撤={c['mdd']:.2%}")


def fyear(name, tr):
    p(name, ' '.join(f"{y}:{len(v)}笔/{np.mean(v):+.2f}/{sum(v) * W6:+.2%}" for y, v in by_year(tr, 'ret').items()))


def prow(name, tr, da, days, stk=True):
    if not tr:
        p(name, 'n=0')
        return
    r = [t['pnl'] for t in tr]
    c = curve({d: W7 * x for d, x in da.items()}, days)
    c1 = curve(da, days)
    lo, hi = boot(r, 3)
    s = [t['stk'] for t in tr]
    p(f"{name:<34} n={len(r):4d} 轮={P.episodes(tr):3d} 赚={np.mean([x > 0 for x in r]):.3f} 均值={np.mean(r):+.3%} t={tstat(r):+.2f} 区间=[{lo:+.3%},{hi:+.3%}] 最差={min(r):+.2%} "
      f"占10%:总={c['tot']:+.2%} 年化={c['ann']:+.2%} 回撤={c['mdd']:.2%} 满额夏普={c1['sharpe']:+.2f} 满额回撤={c1['mdd']:.1%} 同期股票均值={np.mean(s):+.3%}")


def fly():
    f = F.Fly()
    days = [d for d in f.days if A <= d <= B]
    p('SPXW 交易日', len(days), '到期日', len([e for e in f.exps if A <= e <= B]), '有翻转位', sum(f.prof.get(d) is not None and f.prof[d][1] is not None for d in days))
    if A > 20190000:
        fr = [(20251103, 6825), (20251110, 6785), (20251117, 6785), (20251124, 6730), (20251201, 6745), (20251208, 6785), (20251215, 6845), (20251229, 6845), (20260105, 6895), (20260112, 6900), (20260120, 6945)]
        x = F.flip_table(f, fr)
        for d, h, z, s in x:
            p('翻转位对照', d, '他', h, '我', None if z is None else round(z), '前收', round(s), '差', None if z is None else f'{z / h - 1:+.2%}')
    kw = dict(a=A, b=B)
    tr, sk = f.run(**kw)
    p('主规则跳过', sk)
    frow('主规则 全价差', tr, days)
    frow('主规则 半价差', f.run(fill=0.5, **kw)[0], days)
    frow('主规则 中间价无佣金', f.run(fill=0, **kw)[0], days)
    fyear('逐年 全价差', tr)
    fyear('逐年 中间价', f.run(fill=0, **kw)[0])
    n, a, b = F.mirror_test(tr, f)
    p('吸引力检验 同样距离 落在大持仓侧', a, '反方向', b, '共', n)
    for nm, k in [('对照 不加条件', dict(gamma=None, event=False, vmax=None)), ('对照 中心=现价', dict(how='atm')), ('对照 中心=最近25整数', dict(how='round')), ('对照 反方向', dict(mirror=True)),
                  ('只去掉伽马条件', dict(gamma=None)), ('翻转位下方', dict(gamma='neg')), ('翻转位下方 不限VIX', dict(gamma='neg', vmax=None)), ('只去掉消息条件', dict(event=False)), ('不限VIX', dict(vmax=None)), ('VIX<16', dict(vmax=16.0)), ('VIX<25', dict(vmax=25.0)),
                  ('当天10点进', dict(entry=hm(10))), ('当天12点进', dict(entry=hm(12))), ('当天14点进', dict(entry=hm(14))), ('当天15点进', dict(entry=hm(15))),
                  ('宽度x0.5', dict(wmul=0.5)), ('宽度x1.5', dict(wmul=1.5)), ('宽度x2', dict(wmul=2.0)), ('宽度x3', dict(wmul=3.0)),
                  ('50整数', dict(step=50.0)), ('任意5点', dict(step=5.0)), ('范围0.5%', dict(rng=0.005)), ('只看当天到期持仓', dict(src='exp')),
                  ('不提前卖', dict(tp=None)), ('2倍卖一半', dict(tp=2.0)), ('5倍卖一半', dict(tp=5.0)), ('15:55平不等结算', dict(close_ms=hm(15, 55)))]:
        t0 = f.run(**{**kw, **k})[0]
        frow(nm, t0, days)
        frow('   └中间价', f.run(**{**kw, **k, 'fill': 0})[0], days)
    top = sorted(tr, key=lambda t: -t['ret'])[:8]
    p('最好几笔', [(t['d'], round(t['ret'], 1)) for t in top])
    x = sorted(t['ret'] for t in tr)
    p('去掉最好 1/3/5 笔后均值', [round(float(np.mean(x[:-k])), 3) for k in (1, 3, 5)])
    lose = best = 0
    for t in tr:
        lose = lose + 1 if t['ret'] < 0 else 0
        best = max(best, lose)
    p('最长连亏', best)
    sr = [t['idx'] for t in tr]
    p('同期拿指数 均值', f'{np.mean(sr):+.4%}', 't', round(tstat(sr), 2))
    if B > 20260101:
        for T, K in ((20251231, 6850.0), (20260102, 6900.0), (20260120, 6850.0), (20260911, 7665.0)):
            p('重放他写过的中心', T, F.replay(f, T, K))
        frow('他写盈利的这段 2025-10 起', [t for t in tr if t['d'] >= 20251001], [d for d in days if d >= 20251001])
        t0 = f.run(fill=0, **kw)[0]
        frow('   └中间价', [t for t in t0 if t['d'] >= 20251001], [d for d in days if d >= 20251001])
    for nm, k in (('全部到期日', dict(gamma=None, event=False, vmax=None)), ('翻转位上方', dict(event=False, vmax=None)), ('全部 只看当天到期持仓', dict(gamma=None, event=False, vmax=None, src='exp')),
                  ('全部 当天10点', dict(gamma=None, event=False, vmax=None, entry=hm(10))), ('全部 当天14点 当天到期持仓', dict(gamma=None, event=False, vmax=None, entry=hm(14), src='exp'))):
        t0 = f.run(**{**kw, **k, 'fill': 0})[0]
        n, x, y = F.mirror_test(t0, f)
        p('吸引力检验', nm, '落在大持仓侧', x, '反方向', y, '共', n, 'z', round((x - y) / max(1, (x + y)) ** 0.5, 2))
    for nm, k in (('现价中心 半价差', dict(how='atm', fill=0.5)), ('现价中心 不加条件 中间价', dict(how='atm', fill=0, gamma=None, event=False, vmax=None)), ('现价中心 翻转位上方 不限VIX 中间价', dict(how='atm', fill=0, vmax=None)),
                  ('现价中心 翻转位下方 不限VIX 中间价', dict(how='atm', fill=0, vmax=None, gamma='neg')), ('现价中心 当天10点 中间价', dict(how='atm', fill=0, entry=hm(10))), ('现价中心 当天10点 全价差', dict(how='atm', entry=hm(10)))):
        frow('探索 ' + nm, f.run(**{**kw, **k})[0], days)
    del f
    q = F.Fly('QQQ', 'QQQ', 'QQQ')
    days = [d for d in q.days if A <= d <= B]
    k0 = dict(step=5.0, close_ms=hm(15, 55), **kw)              # ETF 期权实物交割，到期日 15:55 前必须平掉
    t0, _ = q.run(**k0)
    frow('QQQ 同一套规则 全价差', t0, days)
    fyear('QQQ 逐年 全价差', t0)
    frow('QQQ 半价差', q.run(fill=0.5, **k0)[0], days)
    t0 = q.run(fill=0, **k0)[0]
    frow('QQQ 中间价', t0, days)
    p('QQQ 吸引力检验', F.mirror_test(t0, q))
    frow('QQQ 对照 中心=现价 全价差', q.run(how='atm', **k0)[0], days)
    frow('QQQ 对照 中心=现价 中间价', q.run(how='atm', fill=0, **k0)[0], days)
    frow('QQQ 不加条件 中间价', q.run(**{**k0, 'fill': 0, 'gamma': None, 'event': False, 'vmax': None})[0], days)


def put(s):
    kw = dict(a=A, b=B)
    q = P.Put(s)
    days = [d for d in q.days if A <= d <= B]
    p('=====', s, '交易日', len(days), '平价价格与日线差 中位/99%', f'{np.median(q.gap):.3%}', f'{np.quantile(q.gap, 0.99):.2%}')
    tr, da = q.run(**kw)
    prow('主规则 止损版 全价差', tr, da, days)
    prow('主规则 止损版 中间价', *q.run(fill=0, **kw), days)
    t2, d2 = q.run(stop=None, **kw)
    prow('他的版本 不止损接货', t2, d2, days)
    prow('他的版本 中间价', *q.run(stop=None, fill=0, **kw), days)
    for nm, t in (('止损版', tr), ('他的版本', t2)):
        p(nm, '逐年', ' '.join(f"{y}:{len(v)}笔/{sum(v) * W7:+.2%}" for y, v in by_year(t, 'pnl').items()))
        p(nm, '最差', [(x['d'], x['out'], f"{x['pnl']:+.1%}", x['how']) for x in sorted(t, key=lambda x: x['pnl'])[:4]])
    for nm, t in (('止损版', tr), ('他的版本', t2)):
        p(nm, '持有交易日 中位/最长', int(np.median([x['n'] for x in t] or [0])), max([x['n'] for x in t] or [0]), '占用天数比例', f"{sum(x['n'] for x in t) / len(days):.0%}", '途中最大浮亏', f"{min([x['low'] for x in t] or [0]):+.1%}")
    p('他的版本 逐笔', [(x['d'], x['out'], f"{x['pnl']:+.1%}", f"{x['low']:+.0%}") for x in t2])
    prow('止损=跌破前20天最低收盘', *q.run(**{**kw, 'stop': 'recent'}), days)
    u, du = q.run(trig=False, **kw)
    prow('对照 不等大跌一直卖 止损版', u, du, days)
    prow('对照 不等大跌一直卖 他的版本', *q.run(trig=False, stop=None, **kw), days)
    i0, i1 = q.ix[days[0]], q.ix[days[-1]]
    bh = {q.all[i]: q.arr[i] / q.arr[i - 1] - 1 for i in range(i0 + 1, i1 + 1)}
    c = curve(bh, days)
    p('对照 一直持有 满额', f"总={c['tot']:+.1%} 夏普={c['sharpe']:+.2f} 回撤={c['mdd']:.1%}")
    for nm, k in [('跌0.75', dict(mult=0.75)), ('跌1.5', dict(mult=1.5)), ('不限VIX', dict(vmin=None)), ('VIX>=25', dict(vmin=25.0)), ('VIX>=30', dict(vmin=30.0)), ('不等反弹日', dict(up=False)), ('不避财报', dict(earn=False)),
                  ('到期13-20天', dict(dte=(13, 20))), ('到期25-40天', dict(dte=(25, 40))), ('一档0.25', dict(deltas=(0.25,))), ('更近 .5/.4/.3', dict(deltas=(0.5, 0.4, 0.3))), ('更远 .2/.15/.1', dict(deltas=(0.2, 0.15, 0.1))),
                  ('不提前收', dict(tp=None)), ('收五成', dict(tp=0.5)), ('接货最多20天', dict(stop=None, hold=20))]:
        prow(nm + ' 止损版' if 'stop' not in k else nm, *q.run(**{**kw, **k}), days)
        if 'stop' not in k:
            prow(nm + ' 不止损', *q.run(**{**kw, **k, 'stop': None}), days)
    p('缺报价按公式估的次数', q.miss)


if __name__ == '__main__':
    fly() if sys.argv[1] == 'fly' else put(sys.argv[1])
