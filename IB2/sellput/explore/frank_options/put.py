"""打法 7：大跌后卖 put，用更低的价格接货。每天 15:45 看一次、动一次手。收益按"占用的接货现金"算，再乘账户占比。"""
import math

import numpy as np

import events as E
from lib import days_between, hm, ibkr, load, yf

SPLIT = {'SOXL': [(20210302, 15.0)], 'SMH': [(20230505, 2.0)]}
FEE = 0.06
T45, T16 = hm(15, 45), hm(16)


def ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bsput(S, K, T, s):
    d1 = (math.log(S / K) + s * s * T / 2) / (s * math.sqrt(T))
    return K * ncdf(-(d1 - s * math.sqrt(T))) - S * ncdf(-d1), ncdf(d1) - 1


def ivput(p, S, K, T):
    lo, hi = 0.02, 5.0
    for _ in range(50):
        m = (lo + hi) / 2
        if bsput(S, K, T, m)[0] < p:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2


class Put:
    def __init__(self, sym):
        self.sym = sym
        q = load(f'put_{sym}_*.parquet')
        self.q = {}
        for (d, e), t in q.partition_by('date', 'expiration', as_dict=True).items():
            self.q.setdefault(d, {})[e] = (t['strike'].to_numpy(), t['bid'].to_numpy(), t['ask'].to_numpy())
        sp = load(f'spot_{sym}_*.parquet').sort('expiration')
        self.s = {}
        for d, m, e, f in sp.select('date', 'ms_of_day', 'expiration', 'fwd').iter_rows():
            if e > d and f:
                self.s.setdefault((d, m), f)           # 最近的未到期合约
        self.days = sorted({d for d, m in self.s if m == T45})
        self.fac = {d: math.prod([k for x, k in SPLIT.get(sym, []) if d < x] or [1.0]) for d in self.days}
        y = yf(sym)
        self.vix = yf('_VIX')
        hist = {d: c for d, c in y.items() if d < self.days[0]}
        self.cl = dict(hist)                           # 复权到最新的收盘
        self.gap, self.miss = [], 0
        for d in self.days:
            c = self.s.get((d, T16)) or self.s[(d, T45)]
            c /= self.fac[d]
            self.cl[d] = y.get(d, c)
            if d in y:
                self.gap.append(abs(c / y[d] - 1))
        self.all = sorted(self.cl)
        self.ix = {d: i for i, d in enumerate(self.all)}
        arr = np.array([self.cl[d] for d in self.all])
        lr = np.concatenate([[0.0], np.diff(np.log(arr))])
        self.arr = arr
        self.sig = np.array([lr[max(1, i - 249):i + 1].std() if i > 60 else np.nan for i in range(len(arr))])
        self.prev = {b: a for a, b in zip(self.all, self.all[1:])}

    def px(self, d, m=T45):
        v = self.s.get((d, m))
        return None if v is None else v

    def drop(self, d, look=20):
        """今天 15:45 相对过去 look 天最高收盘的跌幅，单位是"一个月的正常波动"（日波动 × 根号 look）。"""
        i = self.ix[d]
        if i < 80:
            return None, None
        s = self.s[(d, T45)] / self.fac[d]
        x = s / self.arr[i - look:i].max() - 1
        return x / (self.sig[i - 1] * math.sqrt(look)), x

    def pick(self, d, dte, deltas):
        S = self.px(d)
        ex = sorted(e for e in self.q.get(d, {}) if days_between(d, e) >= dte[0] and days_between(d, e) <= dte[1])
        for e in ex:
            K, b, a = self.q[d][e]
            T = (days_between(d, e) + 0.01) / 365
            m = (K < S) & (b > 0) & (a > b) & (a - b <= np.maximum(0.6 * (a + b) / 2, 0.10))
            if m.sum() < 3:
                continue
            Km, bm, am = K[m], b[m], a[m]
            dl = np.array([bsput(S, k, T, ivput((x + y) / 2, S, k, T))[1] for k, x, y in zip(Km, bm, am)])
            leg = []
            for t in deltas:
                i = int(np.argmin(np.abs(dl + t)))
                if abs(dl[i] + t) < 0.08 and all(abs(Km[i] - z[0]) > 1e-9 for z in leg):
                    leg.append((float(Km[i]), float(bm[i]), float(am[i]), float(dl[i])))
            if len(leg) >= min(2, len(deltas)):
                return e, leg
        return None

    def ask(self, d, e, k):
        v = self.q.get(d, {}).get(e)
        if v is None:
            return None
        i = int(np.searchsorted(v[0], k - 1e-6))
        return (float(v[1][i]), float(v[2][i])) if i < len(v[0]) and abs(v[0][i] - k) < 1e-6 else None

    def run(self, mult=1.0, vmin=20.0, up=True, earn=True, dte=(5, 12), deltas=(0.35, 0.25, 0.15), stop='low', tp=0.8, hold=None, fill=1.0, trig=True,
            a=20160101, b=20261031):
        """trig=False：不看大跌，空了就卖（基准）。stop='low' = 跌破最低那档行权价就全平；'recent' = 跌破进场前 20 天最低收盘就全平；None = 不止损。
        hold = 接货后最多拿几个交易日；None = 一直拿到价格回到接货价。
        返回逐笔（一次开仓的几档合成一笔）和按接货现金算的每日收益。"""
        tr, daily = [], {}
        pos = None
        for d in self.days:
            if not a <= d <= b:
                continue
            S, S16 = self.px(d), self.px(d, T16) or self.px(d)
            split = any(d >= x and pos and pos['d'] < x for x, _ in SPLIT.get(self.sym, []))
            if pos:
                nav0, risk = pos['nav'], False
                if split:                                    # 拆股当天：按前一天的净值平掉，不猜调整后的合约
                    pos['legs'], pos['sh'] = [], []
                    pos['cash'] = nav0
                if stop == 'low' and S < pos['kmin'] or stop == 'recent' and S / self.fac[d] < pos['rlow']:
                    risk = True
                live = []
                for L in pos['legs']:
                    z = self.ask(d, pos['e'], L['k'])
                    last = d >= pos['e']
                    cost = None
                    if z is None and not last:
                        # 当天这份合约没有报价：用它上一次的波动率按公式估，买回价再加 3%
                        v = max(bsput(S, L['k'], (days_between(d, pos['e']) + 0.01) / 365, L['iv'])[0], L['k'] - S, 0.01)
                        z = (v * 0.97, v * 1.03 + 0.01)
                        self.miss += 1
                    if z:
                        m = (z[0] + z[1]) / 2
                        L['m'] = m
                        if not last:
                            L['iv'] = ivput(m, S, L['k'], (days_between(d, pos['e']) + 0.01) / 365)
                        px = m + fill * (z[1] - m)
                        if risk or (tp and px <= (1 - tp) * L['p'] and not last):
                            cost = px + (ibkr(m, 1, FEE) / 100 if fill > 0 else 0.0)
                    if cost is not None:
                        pos['cash'] -= cost * L['w']
                        pos['how'].append('止损' if risk else '收八成')
                    elif last:
                        ST = S16 if d == pos['e'] else S
                        if ST < L['k']:
                            pos['cash'] -= L['k'] * L['w']
                            pos['sh'].append(dict(k=L['k'], w=L['w'], d=d))
                            pos['how'].append('接货')
                        else:
                            pos['how'].append('归零')
                    else:
                        live.append(L)
                pos['legs'] = live
                keep = []
                for H in pos['sh']:
                    n = self.ix[d] - self.ix[H['d']]
                    if n > 0 and (S >= H['k'] or risk or (hold and n >= hold)):
                        pos['cash'] += S * (1 - 0.0001 * fill) * H['w']
                        pos['how'].append('反弹卖' if S >= H['k'] else '货止损')
                    else:
                        keep.append(H)
                pos['sh'] = keep
                nav = pos['cash'] - sum(L['m'] * L['w'] for L in pos['legs']) + sum((S16 if H['d'] == d else S) * H['w'] for H in pos['sh'])
                daily[d] = nav - nav0
                pos['nav'] = nav
                pos['low'] = min(pos['low'], nav)
                pos['days'] += 1
                if not pos['legs'] and not pos['sh']:
                    pos['t']['pnl'], pos['t']['out'], pos['t']['how'], pos['t']['low'] = nav, d, '/'.join(pos['how']), pos['low']
                    pos['t']['n'] = pos['days']
                    j = min(self.ix[d], len(self.arr) - 1)
                    pos['t']['stk'] = self.arr[j] / (pos['t']['S'] / self.fac[pos['d']]) - 1
                    tr.append(pos['t'])
                    pos = None
                    continue
            if pos:
                continue
            z, x = self.drop(d)
            if z is None:
                continue
            if trig:
                v = self.vix.get(self.prev.get(d))
                if z > -mult or (vmin and (v is None or v < vmin)):
                    continue
                if up and not S / self.fac[d] > self.cl[self.prev[d]]:
                    continue
            p = self.pick(d, dte, deltas)
            if p is None:
                continue
            e, leg = p
            if trig and earn and any(d <= q <= e for q in E.EARN):
                continue
            if any(d < s <= e for s, _ in SPLIT.get(self.sym, [])):
                continue
            wt = 1.0 / sum(k for k, *_ in leg)               # 几档合计接货金额 = 1；w 是每 1 元接货现金对应的股数
            legs, cash = [], 0.0
            for k, bid, ask, dl in leg:
                m = (bid + ask) / 2
                pr = m - fill * (m - bid)
                cash += (pr - (ibkr(m, 1, FEE) / 100 if fill > 0 else 0.0)) * wt
                legs.append(dict(k=k, p=pr, m=m, w=wt, iv=ivput(m, S, k, (days_between(d, e) + 0.01) / 365)))
            nav = cash - sum(L['m'] * L['w'] for L in legs)
            daily[d] = daily.get(d, 0.0) + nav
            t = dict(d=d, S=S, e=e, ks=[k for k, *_ in leg], prem=cash, z=z, drop=x, vix=self.vix.get(self.prev.get(d)))
            j = self.ix[d]
            pos = dict(rlow=float(self.arr[j - 20:j].min()), d=d, e=e, legs=legs, sh=[], cash=cash, nav=nav, kmin=min(k for k, *_ in leg), how=[], low=nav, days=0, t=t)
        if pos:
            t = pos['t']
            t.update(pnl=pos['nav'], out=self.days[-1], how='/'.join(pos['how'] + ['未了结']), low=pos['low'], n=pos['days'],
                     stk=self.arr[-1] / (t['S'] / self.fac[pos['d']]) - 1)
            tr.append(t)
        return tr, daily


def episodes(tr, gap=20):
    """相隔不到 gap 个日历日的开仓算同一轮大跌。"""
    n, last = 0, None
    for t in tr:
        if last is None or days_between(last, t['d']) > gap:
            n += 1
        last = t['out']
    return n
