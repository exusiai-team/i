"""E20：VS15 的 5 条流改用 Section 1256 指数期权（IWM → RUTW、SPY → SPXW）的配对逐笔比较（issue #41 记录 26 第十三轮，判定规则事先登记）。

为什么：指数期权按 60% 长期 + 40% 短期计税（联邦最高约 26.8% 对 37%），同样的税前收益税后约多 16%，所以税前只要 ≥ ETF 的 0.86 倍就不吃亏；
现金结算、欧式，没有提前指派和到期买回短腿。一张名义约为 ETF 的 10 倍，只对 $1M 账户有意义。
口径：两边都在开仓日 15:50 按当时的链选腿（指数只下了 15:00–16:00 的分钟报价，iq.START），同一 (星期几, h, Δ, 宽)、同一止盈 / 停损规则
（strategy.STREAMS 的 tp / stop 换成 rules 的 ct / cs，同 l_spy1550 的成交表）、门槛 union；ETF 到期按 IBKR 规则（isim.to_trade 默认），
指数按 ^RUT / ^GSPC 收盘现金结算（band = −1，不买回）；费用每张每腿 ETF $0.65、指数 $1.2。只取两边都开得出来的开仓日。
rr = 一笔总盈亏 / 开仓最大亏损。

  build    → out/e20_pairs.pkl（不入库，可重建；先 IQ_PROCS=3 iq.py prep SPXW / RUTW）
  report   → out/e20_index.csv：每条流 × 段（IS / OOS / FULL）× slip 的配对 n、均值、比 R、最差一笔、胜率
用法（intraday 目录）：THETADATA_TIER=value python -B e20_index.py build [进程数] && python -B e20_index.py report
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys
import time
from datetime import date

import numpy as np

import ipaths as P
import iq
import isim as I
import rules as R

sys.path.insert(0, str(iq.HERE.parent))
import windows as W  # noqa: E402

OUTP = I.OUT / "e20_pairs.pkl"
MI = iq.mi_of("15:50")
SLIPS = (0.5, 1.0)
FEE = {"IWM": 0.65, "SPY": 0.65, "RUTW": 1.2, "SPXW": 1.2}
INDEX = {"IWM": "RUTW", "SPY": "SPXW"}
# (流, ETF, 星期几, h, Δ, 宽, 规则)：VS15 的 5 条流（strategy.STREAMS）
STREAMS = (("iwm_fri2_d25_w2", "IWM", 4, 2, 0.25, 0.02, "cs_2.0"),
           ("iwm_mon2_d10_w8", "IWM", 0, 2, 0.10, 0.08, "cs_2.0"),
           ("spy_fri2_d15_w2", "SPY", 4, 2, 0.15, 0.02, "cs_2.0"),
           ("spy_fri5_d20_w8", "SPY", 4, 5, 0.20, 0.08, "ct_0.3+cs_2.0"),
           ("spy_thu6_d40_w16", "SPY", 3, 6, 0.40, 0.16, "ct_0.3+cs_2.0"))
START = {"IWM": date(2021, 1, 1), "SPY": date(2023, 1, 1)}      # 指数分钟报价的起点：RUTW 2021-01、SPXW 2023-01


def calendar() -> list:
    return [t for t in iq.data.yf_daily("^GSPC")["date"].to_list() if t >= date(2021, 1, 1)]


def _trades(sym, days, cal, i, wd, H, d, w, rule):
    P.SYM = sym          # P.one / P.Days 读模块级 SYM
    ps, f = P.one(days, cal, i, wd, H, MI, [(d, w)])
    if not ps:
        return None
    I.FEE = FEE[sym]
    band = -1.0 if sym in ("RUTW", "SPXW") else I.BAND
    out = {}
    for slip in SLIPS:
        y = I.to_trade(ps[0], f["F"], slip, R.make(rule), band=band)
        if y is not None:
            out[slip] = (y.total / y.risk, y.risk, y.exit)
    return out


def _job(idx):
    import s7_tiers as T
    cal = calendar()
    days = {s: P.Days(n=8) for s in ("IWM", "SPY", "RUTW", "SPXW")}     # P.Days 按 P.SYM 建 iq.Day，每个标的各一份缓存
    out = []
    for i in idx:
        t0 = cal[i]
        for n, etf, wd, H, d, w, rule in STREAMS:
            if t0.weekday() != wd or t0 < START[etf]:
                continue
            a = _trades(etf, days[etf], cal, i, wd, H, d, w, rule)
            b = _trades(INDEX[etf], days[INDEX[etf]], cal, i, wd, H, d, w, rule)
            if not a or not b:
                continue
            E = cal[i + H]
            if not T.gate_ok((wd, H, d, w), t0, E, "union"):
                continue
            out.append(dict(stream=n, t0=t0, etf=a, idx=b))
    return out


def build():
    cal = calendar()
    idx = [i for i, t in enumerate(cal) if t.weekday() in (0, 3, 4)]
    t0, rows = time.time(), []
    with mp.get_context("spawn").Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 3) as pool:
        for k, r in enumerate(pool.imap_unordered(_job, [idx[k:k + 8] for k in range(0, len(idx), 8)])):
            rows += r
            if k % 20 == 0:
                print(f"{k + 1} 组，{len(rows)} 对，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(rows, protocol=5))
    print(f"写出 {OUTP.name}：{len(rows)} 对，{time.time() - t0:.0f}s")


def report():
    import polars as pl
    rows = pickle.loads(OUTP.read_bytes())
    segs = (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END)))
    out = []
    for n, *_ in STREAMS:
        for seg, (a, b) in segs:
            for slip in SLIPS:
                xs = [(r["etf"][slip][0], r["idx"][slip][0]) for r in rows
                      if r["stream"] == n and a <= r["t0"] <= b and slip in r["etf"] and slip in r["idx"]]
                if not xs:
                    continue
                e, x = np.array(xs).T
                out.append(dict(stream=n, seg=seg, slip=slip, n=len(xs), etf_mean=e.mean(), idx_mean=x.mean(),
                                R=x.mean() / e.mean() if e.mean() > 0 else float("nan"),
                                etf_worst=e.min(), idx_worst=x.min(), etf_win=(e > 0).mean(), idx_win=(x > 0).mean(),
                                corr=float(np.corrcoef(e, x)[0, 1]) if len(xs) > 2 else float("nan")))
    df = pl.DataFrame(out)
    df.write_csv(I.OUT / "e20_index.csv")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.with_columns(pl.col(pl.Float64).round(4)))
    # 事先登记的判定：IS 的 R ≥ 0.86（slip 0.5 与 1.0）且 ETF 均值 > 0；OOS slip 0.5 的 R ≥ 0.86；全段最差一笔指数不比 ETF 深超过 10pp
    g = {(r["stream"], r["seg"], r["slip"]): r for r in out}
    for n, *_ in STREAMS:
        try:
            is5, is10, oos5, full5 = g[(n, "IS", 0.5)], g[(n, "IS", 1.0)], g[(n, "OOS", 0.5)], g[(n, "FULL", 0.5)]
        except KeyError:
            print(n, "缺段，不判")
            continue
        c1 = is5["etf_mean"] > 0 and is5["R"] >= 0.86 and is10["etf_mean"] > 0 and is10["R"] >= 0.86
        c2 = oos5["R"] >= 0.86
        c3 = full5["idx_worst"] >= full5["etf_worst"] - 0.10
        print(f"{n}: IS {c1}（R {is5['R']:.2f} / {is10['R']:.2f}），OOS {c2}（R {oos5['R']:.2f}），最差 {c3}"
              f"（{full5['idx_worst']:.3f} 对 {full5['etf_worst']:.3f}）→ {'采纳' if c1 and c2 and c3 else '维持 ETF'}"
              f"；24% 档 R ≥ 0.93：{is5['R'] >= 0.93 and oos5['R'] >= 0.93}")


if __name__ == "__main__":
    {"build": build, "report": report}[sys.argv[1]]()
