"""打法 6：蝶式，押收盘停在哪。单位：指数点；1 张 = 100 倍。"""
import math

import numpy as np
import polars as pl

import events as E
from lib import book, hm, ibkr, load, quote, yf

FEE = {'SPXW': 0.70, 'QQQ': 0.06, 'SPY': 0.06}          # 每张第三方费用（交易所、清算、监管）估计，SPX 指数期权贵
CHK = [hm(9, 45), hm(10), hm(11), hm(12), hm(13), hm(14), hm(15), hm(15, 30), hm(15, 45), hm(15, 55)]
EV = E.CPI | E.FOMC | E.NFP


class Fly:
    def __init__(self, sym='SPXW', root='SPX', settle='_GSPC'):
        self.sym, self.fee = sym, FEE[sym]
        self.bk = book(load(f'fly_{sym}_*.parquet'))
        sp = load(f'spot_{sym}_*.parquet')
        self.fwd = {(d, m, e): f for d, m, e, f in sp.select('date', 'ms_of_day', 'expiration', 'fwd').iter_rows()}
        self.exps = sorted({k[2] for k in self.bk if k[0] == k[2]})
        self.close = yf(settle)
        last = max(self.close)
        for d, m, e, f in sp.sort('expiration').select('date', 'ms_of_day', 'expiration', 'fwd').iter_rows():
            if m == hm(16) and e > d > last:
                self.close.setdefault(d, f)          # 日线没更新到的尾巴用平价补
        self.vix = yf('_VIX')
        self.days = [d for d in sorted(sp['date'].unique().to_list()) if d in self.close]   # 假日也有指数期权报价，不算交易日
        pr = load(f'prof_{root}_*.parquet')
        g = np.round(np.arange(-0.08, 0.0801, 0.0025), 4)
        self.prof = {d: (s, f, np.array(n)) for d, s, f, n in pr.select('date', 's_prev', 'flip', 'net').iter_rows()}
        self.grid = g
        oi = load(f'oi_{root}_*.parquet')
        self.oi = {}
        for (d, e), t in oi.partition_by('date', 'expiration', as_dict=True).items():
            self.oi[(d, e)] = (t['strike'].to_numpy(), (t['c'] + t['p']).to_numpy())
        self.prev = {b: a for a, b in zip(self.days, self.days[1:])}

    def net(self, d, S):
        """第 d 天早上的持仓结构下，指数在 S 时的做市商净伽马。"""
        p = self.prof.get(d)
        return None if p is None else float(np.interp(S / p[0] - 1, self.grid, p[2]))

    def center(self, d, T, S, how='oi', step=25.0, rng=0.01, src='all'):
        if how == 'atm':
            return round(S / 5) * 5.0 if self.sym == 'SPXW' else float(round(S))
        if how == 'round':
            return round(S / step) * step
        t = self.oi.get((d, 0 if src == 'all' else T))
        if t is None:
            return None
        k, n = t
        m = (np.abs(k / S - 1) <= rng) & (np.abs(k / step - np.round(k / step)) < 1e-9)
        if not m.any() or n[m].max() <= 0:
            return None
        return float(k[m][np.argmax(n[m])])

    def legs(self, d, ms, T, K, w, r):
        q = [quote(self.bk, (d, ms, T, r), k) for k in (K - w, K, K + w)]
        return None if any(x is None or x[1] <= 0 or x[1] < x[0] for x in q) else q

    def run(self, entry='prev1545', how='oi', step=25.0, rng=0.01, src='all', wmul=1.0, wabs=None, gamma='pos', event=True, vmax=20.0,
            tp=3.0, close_ms=None, fill=1.0, mirror=False, a=20160101, b=20261031):
        """fill：0 = 中间价，1 = 买在卖价、卖在买价。返回逐笔列表。"""
        out, skip = [], {}

        def no(x):
            skip[x] = skip.get(x, 0) + 1

        for T in self.exps:
            if not a <= T <= b or T not in self.close:
                continue
            d = self.prev.get(T) if entry == 'prev1545' else T
            if d is None:
                continue
            ms = hm(15, 45) if entry == 'prev1545' else entry
            S = self.fwd.get((d, ms, T))
            if S is None:
                no('无报价')
                continue
            if event and T in EV:
                no('大消息')
                continue
            v = self.vix.get(self.prev.get(d))
            if vmax and (v is None or v >= vmax):
                no('VIX')
                continue
            n = self.net(d, S)
            if gamma and n is None:
                no('无伽马表')
                continue
            if gamma and (n > 0) != (gamma == 'pos'):
                no('伽马')
                continue
            K = self.center(d, T, S, how, step, rng, src)
            if K is None:
                no('无中心')
                continue
            if mirror:                                  # 对照：离现价一样远、方向相反的那个行权价
                g = 5.0 if self.sym == 'SPXW' else 1.0
                K = round((2 * S - K) / g) * g
            unit = 5.0 if self.sym == 'SPXW' else 1.0
            w = wabs or max(unit, round(20 * wmul * S / 6850 / unit) * unit) if self.sym == 'SPXW' else wabs or max(unit, round(0.0029 * wmul * S))
            r = 'C' if K >= S else 'P'
            q = self.legs(d, ms, T, K, w, r)
            if q is None:
                no('缺腿')
                continue
            m = [(x[0] + x[1]) / 2 for x in q]
            h = [(x[1] - x[0]) / 2 for x in q]
            mid = m[0] - 2 * m[1] + m[2]
            deb = mid + fill * (h[0] + 2 * h[1] + h[2])
            if deb <= 0.02 or mid <= 0:
                no('价格异常')
                continue
            com = (ibkr(m[0], 1, self.fee) + ibkr(m[1], 2, self.fee) + ibkr(m[2], 1, self.fee)) / 100 if fill > 0 else 0.0
            ST = self.close[T]
            pay = max(0.0, w - abs(ST - K))
            got, sold, best = 0.0, 0.0, 0.0
            for c in CHK if (tp or close_ms) else []:
                if d == T and c <= ms:
                    continue
                z = self.legs(T, c, T, K, w, r)
                if z is None:
                    continue
                zm = [(x[0] + x[1]) / 2 for x in z]
                zh = [(x[1] - x[0]) / 2 for x in z]
                val = zm[0] - 2 * zm[1] + zm[2] - fill * (zh[0] + 2 * zh[1] + zh[2])
                val -= (ibkr(zm[0], 1, self.fee) + ibkr(zm[1], 2, self.fee) + ibkr(zm[2], 1, self.fee)) / 100 if fill > 0 else 0.0
                best = max(best, val / deb)
                if tp and not sold and val >= tp * deb:
                    got, sold = 0.5 * val, 0.5
                if close_ms and c == close_ms and val > 0:
                    got, sold = got + (1 - sold) * val, 1.0
            pnl = got + (1 - sold) * pay - deb - com
            out.append(dict(d=T, ent=d, S=S, K=K, w=w, r=r, mid=mid, deb=deb, com=com, ST=ST, pay=pay, sold=sold, pnl=pnl, ret=pnl / (deb + com), vix=v, gross=pay - mid,
                            dist=K / S - 1, hit=abs(ST - K) < w, best=best, idx=ST / S - 1))
        return out, skip


def mirror_test(tr, fl):
    """大持仓行权价 K 和离现价一样远的反方向行权价，收盘落在 ±宽度内的次数各是多少。"""
    a = b = n = 0
    for t in tr:
        if abs(t['K'] - t['S']) < 1e-9:
            continue
        n += 1
        a += abs(t['ST'] - t['K']) < t['w']
        b += abs(t['ST'] - (2 * t['S'] - t['K'])) < t['w']
    return n, a, b


def replay(fl, T, K, w=20.0):
    """重放他写过的中心：前一天 15:45 按全价差买，看到期日各时刻最多值几倍、结算值几倍。"""
    d = fl.prev.get(T)
    S = fl.fwd.get((d, hm(15, 45), T))
    if S is None:
        return None
    r = 'C' if K >= S else 'P'
    q = fl.legs(d, hm(15, 45), T, K, w, r)
    if q is None:
        return None
    deb = q[0][1] - 2 * q[1][0] + q[2][1]
    v = []
    for c in CHK:
        z = fl.legs(T, c, T, K, w, r)
        if z:
            v.append((z[0][0] - 2 * z[1][1] + z[2][0]) / deb)
    return dict(S=round(S), K=K, 成本=round(deb, 1), 收盘=round(fl.close[T], 1), 盘中最高倍数=round(max(v), 1) if v else None, 结算倍数=round(max(0.0, w - abs(fl.close[T] - K)) / deb, 1))


def flip_table(fl, rows):
    out = []
    for d, h in rows:
        x = [k for k in sorted(fl.prof) if k >= d][:1]
        if x:
            out.append((x[0], h, fl.prof[x[0]][1], fl.prof[x[0]][0]))
    return out


def n_or(x, f='{:.2f}'):
    return '-' if x is None or (isinstance(x, float) and math.isnan(x)) else f.format(x)


_ = pl
