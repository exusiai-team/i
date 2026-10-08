"""甜点平仓日（重做）：A / B 档实际流的"开哪个到期、哪天平仓"，只用已缓存的真实 EOD 盘口，不下载、不合成。

问题：流现在是"开仓后第 h 个交易日到期、持有到期"。把到期 H' 与平仓日 c 放开（H' = 1..10 个交易日，c = 1..H'），
有没有哪个组合稳定好于现状？尤其是两类：
  同日出场  c = 流的 h、H' > h：开一个更晚的到期、在原来的出场日提前平仓（要付平仓佣金和半价差，但不用等结算）；
  别的日子  c ≠ h：提前平仓，或不同到期。
前一轮研究（weekend/w04_cycle.py）只比较过周五开仓、下周五到期的旧结构，结论是用最近到期并结算比提前平仓好得多
（结算没有平仓成本）；这里用现在的 A / B 流再检验一遍。

方法
  面板  本脚本自建 out/closeday_panel_<SYM>.pkl：每个流的 (星期, Δ, 宽度) × H' = 1..10，选腿与 panel.py 相同
        （panel.book 只留 NYSE 交易日，opt/g01_paths.one，normal_gap 排除中间休市的单）。第 c 个收盘的盘口就是
        路径里的第 c 项，所以"第 c 日不是正常交易日序列"的单在选腿时已被 normal_gap 排除（本脚本再核一次 c 日的日历跨度）。
  口径  与 cells.py / g_lib.to_trade 相同：开仓 = mid 往对手方让 slip × 半价差，开仓佣金 $0.65/张/腿；
        c < H'：第 c 个收盘按 mid − slip × 半价差 平仓，再收一次平仓佣金；c = H'：持有到期按结算价内在价值，无佣金（HOLD）。
        ror = 损益 / 开仓时最大亏损（宽度 − 净权利金）。止盈 30% 的流另加 TP30 版本：前 c − 1 个收盘按 gain ≥ 30% 检查
        （同 g_lib.tp_rule），触发就平仓；否则在第 c 个收盘平仓（c < H'）或持有到期（c = H'，即 TP30-then-hold）。
  门槛  VIX ≤ 30（开仓日）；周五开仓 VIX / VIX3M < 1；FOMC 决议日落在 (t0, 第 c 个收盘日] 内不开（c ≥ 2，即持有 ≥ 2 个交易日；
        c = H' 时窗口就是 (t0, E]），所以早平的候选 FOMC 窗口更短，样本可能比现状多。ETF 无财报门槛。
  统计  每个 (流, TP 版本, H', c, slip 0.5 / 1.0)：n、均值、t（按开仓日，每个开仓日一笔）、P0 / DEV / REP 均值（common.seg）、
        亏损占比、2% 分位、最差、每持有日均值 mean_pd（= mean / c，粗略的资金占用尺度）；HOLD 格另报结算价落在两个行权价之间（Kl < S < Ks）的占比
        （这类单到期要用一笔短腿买回，每组约几美元含 $0.65 佣金，本口径未计）。
        与现状流（同 slip、同开仓日交集）配对：Δror 均值、配对 t、三段各自的 Δror；"一致" = 有数据的各段（至少 2 段）Δror 全为正（IWM 周二到期 2024-04 前无 P0 样本）。
  最优  closeday_best.csv：每个流的 current、best_same_exit（c = h、H' > h 里均值最高）、best_overall（全部候选里均值最高）、
        best_consistent（三段都好于现状的候选里均值最高）。候选要求 n ≥ 现状的 70%（且 ≥ 30）。
输出 out/closeday.csv（全部格）、out/closeday_best.csv、out/closeday_panel_<SYM>.pkl（缓存，存在则复用，--rebuild 重建）。

局限
  · 每个流扫了约 50 个 (H', c) 格，取最大值有选择偏差，t 没做多重检验修正；只有三段全正才算稳健，仍是同一份 3.3 年样本。
  · ror 按每 1 美元开仓风险，不扣资金占用时间：同一出场日的候选占用相同（c = h），别的出场日（c > h）占用更长，不是同一尺度。
  · 只有 IWM / SPY（周一至周五每天到期）有 H' = 1..10 的全部到期；H' = 10 离开仓日 14 天，缓存 max_dte = 14，会丢一部分。
  · HOLD 格里价内夹在两腿之间的单没有计入买回成本；slip 1.0 下平仓一次的成本是 slip 0.5 的两倍。
"""
from __future__ import annotations

import pickle
import sys
import time
from multiprocessing import Pool

import numpy as np
import polars as pl

import common as C
from strategy import normal_gap

HMAX = 10
SLIPS = (0.5, 1.0)
STREAMS = ("iwm_fri1", "iwm_fri1_w4", "iwm_mon1", "iwm_mon1_w4", "iwm_mon2", "iwm_fri2", "spy_fri1_w", "spy_fri5", "spy_thu6")
_B = None


# ---------- 1. 面板 ----------
def combos(sym: str):
    return sorted({(C.S.STREAMS[n].weekday, C.S.STREAMS[n].delta, C.S.STREAMS[n].width) for n in STREAMS if C.S.STREAMS[n].sym == sym})


def _init(sym):
    global _B
    import panel as PN
    _B = PN.book(sym, C.UNIVERSE[sym][0])


def _run(args):
    from g01_paths import one
    sym, ts = args
    cb, out = combos(sym), []
    for t in ts:
        wd = t.weekday()
        for w0, dl, w in cb:
            if w0 != wd:
                continue
            for H in range(1, HMAX + 1):
                x = one(_B, t, {"h": H, "max_gap": normal_gap(wd, H), "put": (dl, w)})
                if x is not None:
                    x.update(sym=sym, wd=wd, H=H, delta=dl, width=w)
                    out.append({k: x[k] for k in ("t0", "E", "Ks", "Kl", "S", "final", "fee", "m", "h", "dates", "sym", "wd", "H", "delta", "width")})
    return out


def build(sym: str) -> list:
    f = C.OUT / f"closeday_panel_{sym}.pkl"
    if f.exists() and "--rebuild" not in sys.argv:
        return pickle.loads(f.read_bytes())
    import panel as PN
    from books import safe_workers
    b = PN.book(sym, C.UNIVERSE[sym][0])
    wds = {w for w, _, _ in combos(sym)}
    dates = [t for t in b.dates if t.weekday() in wds and t <= C.END]
    del b
    w = safe_workers(2.0, cap=8)
    chunks = [(sym, dates[k::w * 4]) for k in range(w * 4)]
    t0, rows = time.time(), []
    with Pool(w, initializer=_init, initargs=(sym,)) as pool:
        for r in pool.imap_unordered(_run, chunks):
            rows += r
    f.write_bytes(pickle.dumps(rows))
    print(f"{sym}: {len(dates)} 个开仓日，{len(rows)} 笔，workers={w}，{time.time() - t0:.0f}s", flush=True)
    return rows


# ---------- 2. 单笔重放 ----------
def replay(p: dict, c: int, tp, slip: float):
    """返回 (ror, 是否到期结算)；盘口不全或开仓即无信用返回 None。c = p["H"] 持有到期。"""
    m, h, H, fee = p["m"], p["h"], p["H"], p["fee"]
    if len(m) != H or c > H:
        return None
    cost0 = m[0] + slip * h[0]
    if cost0 >= 0:
        return None
    risk = (p["Ks"] - p["Kl"]) * 100 + cost0
    if tp is not None:
        for k in range(1, c):
            if (m[k] - slip * h[k] - cost0) / -cost0 >= tp:
                return (m[k] - slip * h[k] - cost0 - 2 * fee) / risk, False
    if c < H:
        return (m[c] - slip * h[c] - cost0 - 2 * fee) / risk, False
    return (p["final"] - cost0 - fee) / risk, True


def gate(p: dict, c: int, sg: dict, fomc) -> bool:
    t0 = p["t0"]
    s = sg.get(t0) or {}
    vix, ts = s.get("vix"), s.get("ts")
    if vix is None or vix > C.S.VIX_MAX:
        return False
    if p["wd"] == 4 and not (ts is not None and ts < C.S.TS_MAX):
        return False
    tc = p["E"] if c == p["H"] else p["dates"][c]
    if (tc - t0).days > normal_gap(p["wd"], c):                  # 第 c 个收盘日不是正常日历跨度（中间休市）
        return False
    return c < 2 or not any(t0 < d <= tc for d in fomc)


def tstat(x: np.ndarray) -> float:
    return float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))) if len(x) > 2 and x.std(ddof=1) > 0 else np.nan


def seg_means(d: dict) -> dict:
    out = {}
    for s in ("P0", "DEV", "REP"):
        v = [r for t, r in d.items() if C.seg(t) == s]
        out[s] = float(np.mean(v)) if v else np.nan
    return out


# ---------- 3. 全部格 ----------
def cells() -> pl.DataFrame:
    sg, fomc = C.sig(), C.fomc_days()
    pan = {s: build(s) for s in ("IWM", "SPY")}
    idx: dict = {}
    for s, rows in pan.items():
        for p in rows:
            idx.setdefault((s, p["wd"], p["delta"], p["width"], p["H"]), []).append(p)
    out = []
    for name in STREAMS:
        st = C.S.STREAMS[name]
        tps = [None] if st.tp is None else [None, st.tp]
        res = {}                                                # (tp, H, c, slip) -> {t0: (ror, expiry, between)}
        for H in range(1, HMAX + 1):
            ps = idx.get((st.sym, st.weekday, st.delta, st.width, H), [])
            for c in range(1, H + 1):
                ok = [p for p in ps if gate(p, c, sg, fomc)]
                for tp in tps:
                    for sl in SLIPS:
                        d = {}
                        for p in ok:
                            r = replay(p, c, tp, sl)
                            if r is not None:
                                d[p["t0"]] = (r[0], r[1], p["Kl"] < p["S"] < p["Ks"])
                        res[(tp, H, c, sl)] = d
        cur = {sl: {t: v[0] for t, v in res[(st.tp, st.h, st.h, sl)].items()} for sl in SLIPS}
        for (tp, H, c, sl), d in res.items():
            if len(d) < 3:
                continue
            r = {t: v[0] for t, v in d.items()}
            x = np.array(list(r.values()))
            sm = seg_means(r)
            hold = [v for v in d.values() if v[1]]
            common = sorted(set(r) & set(cur[sl]))
            diff = {t: r[t] - cur[sl][t] for t in common}
            dx = np.array(list(diff.values()))
            dsm = seg_means(diff)
            av = [v for v in dsm.values() if v == v]                 # 面板里没有的段（IWM 周二到期 2024-04 前）不参与"三段一致"
            is_cur = (H == st.h and c == st.h and tp == st.tp)
            cat = "current" if is_cur else ("same_exit" if c == st.h and H > st.h else "other")
            out.append(dict(
                stream=name, sym=st.sym, wd=st.weekday, delta=st.delta, width=st.width, cur_h=st.h,
                tp="none" if tp is None else f"tp{round(tp * 100)}", H=H, c=c, mode="HOLD" if c == H else "CLOSE", cat=cat, slip=sl,
                n=len(x), mean=x.mean(), t=tstat(x), P0=sm["P0"], DEV=sm["DEV"], REP=sm["REP"],
                loss_share=float((x < 0).mean()), q02=float(np.quantile(x, 0.02)), worst=float(x.min()),
                n_exp=len(hold), between_share=(sum(v[2] for v in hold) / len(hold)) if hold else np.nan,
                n_pair=len(dx), d_mean=dx.mean() if len(dx) else np.nan, d_t=tstat(dx), d_P0=dsm["P0"], d_DEV=dsm["DEV"], d_REP=dsm["REP"],
                mean_pd=x.mean() / c,
                consistent=bool(len(av) >= 2 and all(v > 0 for v in av)) and not is_cur))
    return pl.DataFrame(out, infer_schema_length=None)


# ---------- 4. 每个流的最优 ----------
def best(df: pl.DataFrame) -> pl.DataFrame:
    rows = []
    for name in STREAMS:
        d = df.filter((pl.col("stream") == name) & (pl.col("slip") == 0.5))
        cur = d.filter(pl.col("cat") == "current")
        if cur.is_empty():
            continue
        n0 = cur["n"][0]
        cand = d.filter((pl.col("cat") != "current") & (pl.col("n") >= max(30, 0.7 * n0)))
        picks = [("current", cur),
                 ("best_same_exit", cand.filter(pl.col("cat") == "same_exit").sort("mean", descending=True).head(1)),
                 ("best_overall", cand.sort("mean", descending=True).head(1)),
                 ("best_consistent", cand.filter(pl.col("consistent")).sort("mean", descending=True).head(1))]
        for lab, x in picks:
            if x.is_empty():
                rows.append(dict(stream=name, pick=lab))
                continue
            r = x.row(0, named=True)
            h1 = df.filter((pl.col("stream") == name) & (pl.col("slip") == 1.0) & (pl.col("tp") == r["tp"]) & (pl.col("H") == r["H"]) & (pl.col("c") == r["c"]))
            rows.append(dict(stream=name, pick=lab, tp=r["tp"], H=r["H"], c=r["c"], mode=r["mode"], n=r["n"], mean=r["mean"], mean_pd=r["mean_pd"], t=r["t"],
                             P0=r["P0"], DEV=r["DEV"], REP=r["REP"], loss_share=r["loss_share"], q02=r["q02"], worst=r["worst"],
                             between_share=r["between_share"], n_pair=r["n_pair"], d_mean=r["d_mean"], d_t=r["d_t"],
                             d_P0=r["d_P0"], d_DEV=r["d_DEV"], d_REP=r["d_REP"], consistent=r["consistent"],
                             mean_slip1=h1["mean"][0] if h1.height else np.nan, d_mean_slip1=h1["d_mean"][0] if h1.height else np.nan,
                             d_t_slip1=h1["d_t"][0] if h1.height else np.nan))
    return pl.DataFrame(rows, infer_schema_length=None)


# ---------- 5. 与 realperf_decay 对账 ----------
def sanity(df: pl.DataFrame) -> pl.DataFrame:
    dec = pl.read_csv(C.OUT / "realperf_decay.csv").filter(pl.col("who") == "own").select("stream", pl.col("n").alias("n_decay"), pl.col("mean").alias("mean_decay"))
    cur = df.filter((pl.col("cat") == "current") & (pl.col("slip") == 0.5)).select("stream", "n", "mean")
    return cur.join(dec, on="stream", how="left").with_columns(diff=pl.col("mean") - pl.col("mean_decay"))


def main():
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_width_chars(260); pl.Config.set_float_precision(4)
    df = cells()
    df.write_csv(C.OUT / "closeday.csv")
    b = best(df)
    b.write_csv(C.OUT / "closeday_best.csv")
    print("对账（current 格 vs realperf_decay own）")
    print(sanity(df))
    print(b.select("stream", "pick", "tp", "H", "c", "n", "mean", "t", "P0", "DEV", "REP", "d_mean", "d_t", "d_P0", "d_DEV", "d_REP", "consistent",
                   "mean_slip1", "d_t_slip1", "q02", "worst", "between_share"))
    h = df.filter((pl.col("mode") == "HOLD") & (pl.col("slip") == 0.5) & (pl.col("cat") == "current")).select("stream", "n_exp", "between_share")
    print("current 流持有到期时结算价夹在两个行权价之间的占比")
    print(h)


if __name__ == "__main__":
    main()
