"""SPY 网格 15:50 成交表：让 u_long_select 的选档按唯一口径 L 的完整执行跑（IWM 13:30 + 全部 SPY 流 15:50）。

为什么要：L 规定 SPY 周四流在有分钟报价的日子按 15:50 成交（SPY 分钟缓存现在 2020-01 起），s15_lbasis 只换了 spy_thu6_d20_w16 这一条；
R / I 系选档时 SPY 三个开仓位（周五→周一、周五→下周五、周四→第 6 个交易日）的全部格子都按 EOD 成交打分。
S14 表明 SPY 周四流在 15:50 盘中成交下几笔停损翻转（R1 Calmar 4.14 → 2.47），所以 SPY 的结构和比例是在一个更乐观的执行下选的。
这里把 SPY 网格的每个格子都在开仓日 15:50 按当时的链选腿开一笔，平仓同 EOD：止盈流收盘止盈 30% + 收盘 2 倍停损（rules ct_0.3+cs_2.0），
1 天流持有到期；到期日 15:50 按 IBKR 规则（isim.to_trade）。门槛 union（s7_tiers.gate_ok），与 IWM 13:30、s9_spy 同口径。

  build   SPY 4 个开仓位（S22 起加周五→周二，持有到期 + 收盘 2 倍停损）× wide 网格（Δ 0.05 … 0.40 × 宽 2% … 16%）→ out/i1550_SPY.pkl（不入库，可重建）
  patch   给 u_long_select 的 U_EXEC=L 用：R3.build 先包 s12_resel 的 IWM 13:30，再包本模块的 SPY 15:50；
          尾部预算的 SPY 基准价在有 15:50 成交的日子换成当时的平价远期（同 s15_lbasis）。
          同一天的单按实盘开仓时点抢额度（IWM / RUTW 13:30 在前、SPY 15:50 在后，同 plan.py；2026-10-09 起，issue #41），
          此前按档位列出的顺序，周五 SPY 流排在 IWM 前面，是实盘做不到的顺序。
日历从 2020-01 起（SPY 分钟缓存已到 2020-01；ipaths.calendar 从 2021-06 起是给 IWM 的），没有盘中成交的日子保留 EOD 成交。
用法（intraday 目录，先 IQ_PROCS=1 iq.py prep SPY）：THETADATA_TIER=value python -B l_spy1550.py build [进程数]
"""
from __future__ import annotations

import multiprocessing as mp
import pickle
import sys
import time
from dataclasses import replace
from functools import lru_cache

import ipaths as P
import iq
import isim as I
import rules as R

OUTP = I.OUT / "i1550_SPY.pkl"
MI = iq.mi_of("15:50")
SLOTS = ((4, 1, None), (4, 5, "ct_0.3+cs_2.0"), (3, 6, "ct_0.3+cs_2.0"), (4, 2, "cs_2.0"))      # sf1、sf5、st6、sf2（S22 加）
DS = (0.05, 0.07, 0.10, 0.15, 0.20, 0.30, 0.40)
WS = (0.02, 0.04, 0.08, 0.12, 0.16)
SLIPS = (0.5, 1.0)     # 成交表只建这两档；swap 收到其他 slip 直接报错


def calendar() -> list:
    from datetime import date
    return [t for t in iq.data.yf_daily("^GSPC")["date"].to_list() if t >= date(2020, 1, 1)]


def _job(idx):
    P.SYM = "SPY"
    cal = calendar()
    days = P.Days(n=12)
    out = {}
    for i in idx:
        wd = cal[i].weekday()
        for w_, H, rule in SLOTS:
            if w_ != wd:
                continue
            ps, f = P.one(days, cal, i, wd, H, MI, [(d, w) for d in DS for w in WS])
            rl = R.make(rule) if rule else None
            for p in ps:
                key = (wd, H, round(p["delta"], 2), round(p["width"], 2))
                for slip in SLIPS:
                    y = I.to_trade(p, f["F"], slip, rl)
                    if y is not None:
                        out.setdefault((key, slip), {})[p["t0"]] = (y, p["F0"])
    return out


def build():
    P.SYM = "SPY"
    cal = calendar()
    have = {p.stem.split("_")[1] for p in iq.CACHE.glob("SPY_*.parquet")}
    idx = [i for i, t in enumerate(cal) if t.weekday() in (3, 4) and f"{t:%Y%m}" in have]
    t0, out = time.time(), {}
    with mp.get_context("spawn").Pool(int(sys.argv[2]) if len(sys.argv) > 2 else 2) as pool:
        for k, r in enumerate(pool.imap_unordered(_job, [idx[k:k + 6] for k in range(0, len(idx), 6)])):
            for a, b in r.items():
                out.setdefault(a, {}).update(b)
            if k % 10 == 0:
                print(f"{k + 1} 组，{sum(len(v) for v in out.values())} 笔，{time.time() - t0:.0f}s", flush=True)
    OUTP.write_bytes(pickle.dumps(out, protocol=5))
    print(f"写出 {OUTP.name}：{len(out)} 个 (流, slip)，{sum(len(v) for v in out.values())} 笔，{time.time() - t0:.0f}s")


@lru_cache(maxsize=None)
def table():
    return pickle.loads(OUTP.read_bytes())


@lru_cache(maxsize=None)
def f0_map() -> dict:
    """开仓日 → 15:50 的 SPY 平价远期。只取原来 3 个开仓位（周五→下周五、周五→周一、周四）的，S22 加的周五→周二不改尾部基准价。"""
    out = {}
    for (key, slip), d in table().items():
        if slip == 0.5 and key[:2] != (4, 2):
            for t0, (_, f0) in d.items():
                out.setdefault(t0, f0)
    return out


@lru_cache(maxsize=None)
def _union(key, slip) -> tuple:
    import s7_tiers as T
    return tuple((t0, y) for t0, (y, _) in sorted(table().get((key, slip), {}).items()) if T.gate_ok(key, t0, y.legs[0].exp, "union"))


def swap(trades, sym, slip):
    """SPY 流（不含 RUTW 补位）有 15:50 成交的开仓日换成盘中成交；union 门槛多出来的日子直接用盘中成交开（同 s12_resel.swap）。"""
    import s7_tiers as T
    if slip not in SLIPS:
        raise ValueError(f"15:50 成交表只建了 slip {SLIPS}，slip={slip} 会静默退回 EOD 成交")
    tb = table()
    first, have = {}, {}
    for x in trades:
        first.setdefault(x.info["stream"], x.info)
        have.setdefault(x.info["stream"], set()).add(x.t0)
    out = []
    for x in trades:
        n = x.info["stream"]
        if sym[n] != "SPY":
            out.append(x)
            continue
        key = I.stream_key(n)[1]
        y = tb.get((key, slip), {}).get(x.t0)
        if y is None:
            out.append(x)
        elif T.gate_ok(key, x.t0, y[0].legs[0].exp, "union"):
            out.append(replace(y[0], info=dict(x.info)))
    for n, info in first.items():
        if sym[n] != "SPY":
            continue
        key = I.stream_key(n)[1]
        for t0, y in _union(key, slip):
            if t0 not in have[n]:
                out.append(replace(y, info=dict(info)))
    order = {}
    for x in trades:
        order.setdefault(x.info["stream"], len(order))
    # 同一天按实盘开仓时点抢额度：IWM（含 RUTW 补位）13:30 在前，SPY 15:50 在后，同一时点内保持列出顺序（issue #41 的 D6）
    return sorted(out, key=lambda x: (sym[x.info["stream"]] == "SPY", order[x.info["stream"]]))


def patch(R3, U):
    """R3.build：EOD → IWM 13:30（s12_resel）→ SPY 15:50；尾部基准价 IWM 换 13:30 远期、SPY 换 15:50 远期。重复调用不重复包。"""
    import s12_resel
    s12_resel.patch(R3, U)
    if getattr(R3.build, "_l1550", False):
        return
    orig = R3.build

    def build(weights, slip, gates, *a, **k):
        tr, sym = orig(weights, slip, gates, *a, **k)
        return swap(tr, sym, slip), sym
    build._l1550 = True
    R3.build = build
    sp = U.spot()
    sp["SPY"] = {**sp["SPY"], **f0_map()}


if __name__ == "__main__":
    {"build": build}[sys.argv[1]]()
