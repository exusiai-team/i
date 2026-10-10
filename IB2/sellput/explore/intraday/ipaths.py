"""盘中路径面板：IWM 按星期几的 put 价差，在开仓日某一分钟按当时的链选腿，记录到到期日 16:00 的逐分钟两腿 NBBO。

和 EOD 面板（ab_xasset/panel.py、opt/g01_paths.py）同一套选腿规则，只是全部换成盘中当时看得见的报价：
  到期 E = 开仓日后第 h 个交易日（^GSPC 交易日；中间夹休市的长间隔不做，strategy.normal_gap）。
  短腿 = 开仓分钟 |Δ| 最接近目标的 put（bid > 0），Δ 用当分钟平价远期 F + Black-76（iq.Day.chain）；
  长腿 = 行权价 ≤ 短腿 − 宽度 × F 中最近的一档（与 strat.vertical / Book.by_strike 相同），开仓分钟要有有效报价。
一笔记录（每 1 组价差）：t0、E、Ks、Kl、开仓分钟 mi0、每个交易日在数组里的起点 off、两腿逐分钟 bid / ask（float32，缺分钟向前填）、
到期日收盘价 S（yfinance，与 EOD 回测的结算价同一来源）。另存每个 (t0, E) 的逐分钟平价远期 F（到期日当天 ≈ 现价），给盘中止损和到期日规则用。

两种面板：
  grid    开仓 15:50，Δ ∈ {0.10, 0.15, 0.20, 0.25} × 宽 ∈ {2%, 4%, 8%, 12%} × (周五→周一 / 周二, 周一→周二 / 周三)：平仓规则研究和 EOD 对照。
  entry   现行三档与 PR #15 新三档用到的 IWM 流，开仓分钟 ENTRIES：开仓时点研究；entry2 同一批流、午后每 15 分钟（ENTRIES2）。
输出 out/paths_<kind>_IWM.pkl（不入库，可重建）。用法：python -B ipaths.py grid|entry|entry2
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys
import time
from collections import OrderedDict
from datetime import date

import numpy as np

import iq

sys.path.insert(0, str(iq.OPT))
from strategy import normal_gap  # noqa: E402

OUT = iq.HERE / "out"
SYM = "IWM"
HS = {4: (1, 2), 0: (1, 2)}
DELTAS = (0.10, 0.15, 0.20, 0.25)
WIDTHS = (0.02, 0.04, 0.08, 0.12)
MAIN = "15:50"
ENTRIES = ("09:45", "10:30", "11:30", "12:30", "13:30", "14:30", "15:00", "15:30", "15:45", "15:50", "15:55", "15:59")
# entry2：S2 看到午后开仓更好之后补的细网格（每 15 分钟，12:00 → 15:15；15:50 作对照）
ENTRIES2 = tuple(f"{h:02d}:{m:02d}" for h in (12, 13, 14, 15) for m in (0, 15, 30, 45) if (h, m) <= (15, 15)) + ("15:50",)
# (星期几, h, Δ, 宽)：现行 C80G / B4G / B4XG 与 PR #15 新三档的 IWM 流
TIER_STREAMS = ((4, 1, 0.20, 0.08), (4, 1, 0.20, 0.04), (0, 1, 0.20, 0.08), (0, 1, 0.20, 0.04), (0, 2, 0.20, 0.02),
                (4, 2, 0.20, 0.04), (4, 1, 0.25, 0.12), (0, 1, 0.25, 0.12), (0, 2, 0.10, 0.12), (4, 2, 0.10, 0.12))


def calendar() -> list[date]:
    d = iq.data.yf_daily("^GSPC")["date"].to_list()
    return [t for t in d if t >= date(2021, 6, 1)]


class Days:
    """按日期缓存 iq.Day（同一 worker 顺序处理相邻开仓日，复用最近几天）。"""

    def __init__(self, n=8):
        self.c: OrderedDict = OrderedDict()
        self.n = n

    def __call__(self, t):
        if t not in self.c:
            self.c[t] = iq.Day(SYM, t)
            if len(self.c) > self.n:
                self.c.popitem(last=False)
        return self.c[t]


def fwd_day(day: iq.Day, E) -> np.ndarray:
    """该日 391 分钟的平价远期（到期 E）：|C − P| 最小的 5 档 K + (C − P) 的中位数（短期贴现可忽略）。"""
    ks = [k for k in day.strikes(E, "P") if (E, "C", k) in day.q]
    if not ks:
        return np.full(iq.N_MIN, np.nan, np.float32)
    P = np.array([(day.q[(E, "P", k)][0] + day.q[(E, "P", k)][1]) / 2 for k in ks], float)
    Pb = np.array([day.q[(E, "P", k)][0] for k in ks], float)
    C = np.array([(day.q[(E, "C", k)][0] + day.q[(E, "C", k)][1]) / 2 for k in ks], float)
    Cb = np.array([day.q[(E, "C", k)][0] for k in ks], float)
    cp = C - P
    ok = (Pb > 0) & (Cb > 0) & np.isfinite(cp)
    a = np.where(ok, np.abs(cp), np.inf)
    idx = np.argsort(a, axis=0)[:5]
    K = np.array(ks)[:, None] * np.ones((1, iq.N_MIN))
    v = np.take_along_axis(K + cp, idx, 0)
    good = np.take_along_axis(ok, idx, 0)
    v[~good] = np.nan
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return np.nanmedian(v, axis=0).astype(np.float32)


def one(days: Days, cal, i, wd, H, mi0, specs):
    """开仓日 cal[i]、开仓分钟 mi0、同一 (wd, H) 下若干 (Δ, 宽)：返回 (路径列表, F 记录)。"""
    t0 = cal[i]
    if i + H >= len(cal):
        return [], None
    E = cal[i + H]
    if (E - t0).days > normal_gap(wd, H):
        return [], None
    d0 = days(t0)
    if not d0.ok or E not in d0.exps:
        return [], None
    S = iq.closes(SYM).get(E)
    if S is None:
        return [], None
    ks, pb, pa, F0, dl = d0.chain(E, mi0)
    if not np.isfinite(F0):
        return [], None
    hold = cal[i:i + H + 1]
    dd = [days(t) for t in hold]
    if not all(x.ok for x in dd):
        return [], None
    fwd = np.concatenate([fwd_day(x, E)[(mi0 if k == 0 else 0):] for k, x in enumerate(dd)])
    off = np.cumsum([0] + [iq.N_MIN - mi0] + [iq.N_MIN] * (H - 1))
    out = []
    for delta, width in specs:
        ok = np.isfinite(dl) & (pb > 0)
        if not ok.any():
            continue
        j = np.where(ok)[0][np.argmin(np.abs(dl[ok] + delta))]
        Ks = float(ks[j])
        target = Ks - width * F0
        lower = [k for k in d0.strikes(E, "P") if k <= target + 1e-9]
        if not lower:
            continue
        Kl = max(lower)
        if Kl >= Ks or d0.quote(E, "P", Kl, mi0) is None or d0.quote(E, "P", Ks, mi0) is None:
            continue
        arr = {k: [] for k in ("bs", "as", "bl", "al")}
        last = None
        bad = False
        for k, x in enumerate(dd):
            lo = mi0 if k == 0 else 0
            qs, ql = x.q.get((E, "P", Ks)), x.q.get((E, "P", Kl))
            if qs is None or ql is None:      # 整天缺这张合约：平推上一天最后一笔。iq.PUT_HI 曾为 1.04，崩盘日深度价内短腿因此被平推（E20 修正为 1.35）
                if last is None:
                    bad = True
                    break
                n = iq.N_MIN - lo
                for key, v in zip(("bs", "as", "bl", "al"), last):
                    arr[key].append(np.full(n, v, np.float32))
                continue
            seg = (qs[0][lo:], qs[1][lo:], ql[0][lo:], ql[1][lo:])
            if last is not None:      # 开盘前几分钟缺报价：沿用上一交易日最后一笔
                seg = tuple(np.where(np.isfinite(s), s, l).astype(np.float32) for s, l in zip(seg, last))
            for key, v in zip(("bs", "as", "bl", "al"), seg):
                arr[key].append(v)
            last = tuple(float(s[-1]) for s in seg)
        if bad:
            continue
        p = {k: np.concatenate(v) for k, v in arr.items()}
        if not (np.isfinite(p["bs"][0]) and np.isfinite(p["al"][0])):
            continue
        out.append(dict(t0=t0, E=E, wd=wd, H=H, delta=delta, width=width, mi0=mi0, Ks=Ks, Kl=Kl, S=float(S), F0=float(F0),
                        dS0=float(-dl[j]), dates=hold, off=off, **p))
    return out, dict(t0=t0, E=E, mi0=mi0, F=fwd, off=off)


def job(a):
    kind, idx = a
    cal = calendar()
    days = Days()
    paths, fwds = [], {}
    for i in idx:
        wd = cal[i].weekday()
        if wd not in HS:
            continue
        for H in HS[wd]:
            if kind == "grid":
                runs = [(iq.mi_of(MAIN), [(d, w) for d in DELTAS for w in WIDTHS])]
            else:
                sp = [(d, w) for (a_, h, d, w) in TIER_STREAMS if a_ == wd and h == H]
                if not sp:
                    continue
                runs = [(iq.mi_of(e), sp) for e in (ENTRIES if kind == "entry" else ENTRIES2)]
            for mi0, specs in runs:
                ps, f = one(days, cal, i, wd, H, mi0, specs)
                paths += ps
                if f is not None:
                    fwds[(f["t0"], f["E"], mi0)] = f
    return paths, fwds


def main():
    kind = sys.argv[1]
    cal = calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob(f"{SYM}_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() in HS and f"{t:%Y%m}" in have]
    blocks = [idx[k:k + 8] for k in range(0, len(idx), 8)]            # 相邻开仓日一组，复用 Day 缓存
    t0, paths, fwds = time.time(), [], {}
    with mp.get_context("spawn").Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 3) as pool:
        for k, (ps, fs) in enumerate(pool.imap_unordered(job, [(kind, b) for b in blocks])):
            paths += ps
            fwds.update(fs)
            if k % 10 == 0:
                print(f"{k + 1}/{len(blocks)} 组，{len(paths)} 笔，{time.time() - t0:.0f}s", flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / f"paths_{kind}_{SYM}.pkl").write_bytes(pickle.dumps(dict(paths=paths, fwd=fwds), protocol=5))
    print(f"写出 out/paths_{kind}_{SYM}.pkl：{len(paths)} 笔，{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
