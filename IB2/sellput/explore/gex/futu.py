"""#121 第4轮 H5：按富途课程《Gamma敞口（GEX）：看懂"庄家"行为》的三步法原样检验 IWM（研究层，真实持仓量 + 1 分钟 K 线 + 期权面板）。

课程的做法（course.futunn.com course_id=91343 section_id=260479011）：
  符号：做市商卖 put、买 call → put GEX 记负、call GEX 记正；总 GEX 曲线 = 全部未到期合约在不同标的价格下的净 GEX 加总，与横轴交点 = Gamma Flip。
  Step1 价格在 flip 右侧 = 正 gamma（做市商涨卖跌买，抑制波动、墙是支撑 / 阻力）；左侧 = 负 gamma（越跌越卖，跌破墙加速）。
  Step2 Call Wall = call GEX 柱最高的行权价（上方阻力），Put Wall = put GEX 柱最高的（下方支撑）——只在正 gamma 下成立。
这里：d 当天 06:30 的 OI × 前一日 IV，到期 ≤ 120 天（chain120_IWM），曲线在前收 ×[0.85, 1.15] 上算，flip 取离前收最近的交点。
  A  触价：盘中第一次碰到 put wall（从上）/ call wall（从下）后先弹回 0.5u 还是先穿过 0.5u（u = 30 分钟正常波动），按"墙所在价位的总 GEX 正负"分组；
     全部整数行权价（前收 ±3σ）也按所在价位的总 GEX 正负分组，作对照。
  B  状态：每 30 分钟一格，按格初价格在 flip 哪侧分组，下一格的 |收益| / u（波动）与前后两格收益的同号率（延续）。
  C  周五择时（专题二面板 p2_<HHMM>，市价、不设门槛，2021-10 起；12:00–15:30 每 10 分钟一格）：
     R1 课程的支撑买点：12:00 起第一次碰到 put wall 且墙在正 gamma 区，下一格开仓；没碰到 13:30 开
     R2 躲负 gamma：13:30 价格在 flip 左侧就等，第一次回到右侧的格开，15:30 仍在左侧就 15:30 开
     R3 13:30 在 flip 左侧就不开
  D  持有期：周五 13:30 在 flip 哪侧 → 周五 13:30 → 周二收盘的收益分布（日 σ）与期权每笔收益。
在 IB2/ 下运行：uv run python -B sellput/explore/gex/futu.py"""
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from levels import IB2, OUT, gam, load_bars, ols_cluster  # noqa: E402

sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
from yfdata import daily  # noqa: E402
from scripts import spec  # noqa: E402

TIMING = IB2 / "sellput/explore/timing/out"
GRID = np.linspace(0.85, 1.15, 301)


def profile(ch: pl.DataFrame, d: date, S0: float):
    K, iv, oi = ch["K"].to_numpy(), ch["iv"].to_numpy(), ch["oi"].to_numpy().astype(float)
    T = (np.array([(e - d).days for e in ch["exp"].to_list()]) + 0.5) / 365
    sgn = np.where(ch["put"].to_numpy(), -1.0, 1.0)
    S = S0 * GRID
    curve = np.array([(sgn * gam(s, K, iv, T) * oi).sum() * 100 * s * s * 0.01 for s in S])
    cr = np.flatnonzero(np.sign(curve[:-1]) * np.sign(curve[1:]) < 0)
    flip = None
    if len(cr):
        k = cr[np.argmin(np.abs(GRID[cr] - 1))]
        flip = S[k] + (S[k + 1] - S[k]) * (-curve[k]) / (curve[k + 1] - curve[k])
    g0 = gam(S0, K, iv, T) * oi * 100 * S0 * S0 * 0.01
    by = (pl.DataFrame({"K": K, "g": g0, "put": ch["put"].to_numpy()}).filter((pl.col("K") / S0 - 1).abs() <= 0.10)
          .group_by("K", "put").agg(pl.col("g").sum()))
    pw = by.filter(pl.col("put")).sort("g", descending=True)
    cw = by.filter(~pl.col("put")).sort("g", descending=True)
    return S, curve, flip, (float(pw["K"][0]) if pw.height else None), (float(cw["K"][0]) if cw.height else None)


def at(S, curve, x):
    return float(np.interp(x, S, curve))


def touch(side, K, h, l, c, b):
    hit = np.flatnonzero(l <= K) if side == "sup" else np.flatnonzero(h >= K)
    if not len(hit):
        return None
    i = int(hit[0])
    up, dn = K * math.exp(b), K * math.exp(-b)
    ju, jd = np.flatnonzero(h[i:] >= up), np.flatnonzero(l[i:] <= dn)
    a_, z_ = (ju[0] if len(ju) else 10 ** 6), (jd[0] if len(jd) else 10 ** 6)
    if a_ == z_ == 10 ** 6:
        bo = float(c[-1] > K) if side == "sup" else float(c[-1] < K)
    elif a_ == z_:
        bo = 0.5
    else:
        bo = float(a_ < z_) if side == "sup" else float(z_ < a_)
    return i, bo


def tstat(v):
    v = np.asarray(v, float)
    return v.mean(), v.mean() / (v.std(ddof=1) / math.sqrt(len(v))) if len(v) > 2 else float("nan")


def main():
    a, b = date(2020, 2, 3), spec.DATA_END
    px = daily("IWM").select("date", "close").sort("date")
    dts, cl = px["date"].to_list(), px["close"].to_numpy()
    bars = load_bars("IWM", a, b)
    by = {k[0]: g for k, g in bars.group_by(["d"])}
    ch = pl.read_parquet(Path(OUT) / "chain120_IWM.parquet")
    chd = {k[0]: g for k, g in ch.group_by(["d"])}
    ev, st, day = [], [], []
    for i, d in enumerate(dts):
        if d < a or d > b or d not in by or d not in chd or i < 21:
            continue
        g = by[d].sort("m")
        if g.height < 300:
            continue
        sd = float(np.std(np.diff(np.log(cl[i - 21:i])), ddof=1))
        u = sd * math.sqrt(30 / 390)
        S0 = float(cl[i - 1])
        S, curve, flip, pw, cw = profile(chd[d], d, S0)
        m, o, h, l, c = (g[k].to_numpy() for k in ("m", "open", "high", "low", "close"))
        O = float(o[0])
        fri = d.weekday() == 4
        # A：两面墙 + 全部整数行权价
        cand = [(K, "sup" if K < O else "res") for K in np.arange(math.ceil(S0 * math.exp(-3 * sd)), math.floor(S0 * math.exp(3 * sd)) + 1)
                if K != O]
        for K, side in cand:
            r = touch(side, float(K), h, l, c, 0.5 * u)
            if r is None:
                continue
            j, bo = r
            wall = (side == "sup" and pw == K) or (side == "res" and cw == K)
            k30 = min(j + 30, len(c) - 1)
            sgn = 1 if side == "sup" else -1
            ev.append(dict(d=d, fri=fri, side=side, K=float(K), wall=bool(wall), pos=bool(at(S, curve, K) > 0), bounce=bo,
                           r30=sgn * math.log(c[k30] / K) / u, m=int(m[j])))
        # B：30 分钟一格
        idx = np.arange(0, len(c), 30)
        rr = np.diff(np.log(c[idx]))
        for k in range(1, len(rr)):
            st.append(dict(d=d, pos=bool(at(S, curve, c[idx[k]]) > 0), prev=rr[k - 1] / u, nxt=rr[k] / u))
        # 周五的日表（C、D 用）
        if fri:
            rec = dict(d=d, sd=sd, flip=flip, pw=pw, cw=cw, pw_pos=(at(S, curve, pw) > 0) if pw else None)
            for t in range(720, 931, 10):
                jj = np.flatnonzero(m == t)
                if len(jj):
                    rec[f"S{t}"] = float(c[jj[0]])
                    rec[f"P{t}"] = at(S, curve, float(c[jj[0]])) > 0
                    rec[f"L{t}"] = float(l[max(0, jj[0] - 9): jj[0] + 1].min())
            if i + 2 < len(dts) and "S810" in rec:
                rec["hold"] = math.log(cl[i + 2] / rec["S810"]) / sd
            day.append(rec)
    E, Sx, D = pl.DataFrame(ev), pl.DataFrame(st), pl.DataFrame(day)
    E.write_parquet(Path(OUT) / "futu_events.parquet")
    D.write_parquet(Path(OUT) / "futu_fri.parquet")

    print("== A 触价（bounce 先弹回 0.5u 的比例；r30 = 30 分钟后被弹回的幅度，u 单位）")
    for nm, s in (("全部", E), ("周五", E.filter(pl.col("fri"))), ("挂牌起", E.filter(pl.col("d") >= date(2024, 4, 19)))):
        print(f" [{nm}]")
        print(s.group_by("side", "wall", "pos").agg(pl.len().alias("n"), pl.col("bounce").mean().round(3), pl.col("r30").mean().round(3))
              .sort("side", "wall", "pos").to_pandas().to_string(index=False))
        for side in ("sup", "res"):
            q = s.filter(pl.col("side") == side)
            days = q["d"].to_numpy()
            gi = [np.flatnonzero(days == x) for x in np.unique(days)]
            X = np.column_stack([q["pos"].cast(pl.Float64), q["wall"].cast(pl.Float64), (q["pos"] & q["wall"]).cast(pl.Float64)])
            for y in ("bounce", "r30"):
                bt, tt = ols_cluster(q[y].to_numpy(), X, gi)
                print(f"   {side} {y:6s}: 正gamma {bt[1]:+.3f}（t {tt[1]:+.2f}） 墙 {bt[2]:+.3f}（t {tt[2]:+.2f}） 正gamma×墙 {bt[3]:+.3f}（t {tt[3]:+.2f}）")

    print("\n== B 状态（每 30 分钟一格）：下一格 |收益|（u）、与上一格同号率")
    print(Sx.group_by("pos").agg(pl.len().alias("n"), pl.col("nxt").abs().mean().round(3).alias("|r|"),
                                 ((pl.col("prev") * pl.col("nxt")) > 0).mean().round(3).alias("同号率")).sort("pos"))
    q = Sx.with_columns((pl.col("prev") * pl.col("nxt")).alias("pn"))
    for p in (True, False):
        qq = q.filter(pl.col("pos") == p)
        X, Y = qq["prev"].to_numpy(), qq["nxt"].to_numpy()
        days = qq["d"].to_numpy()
        bt, tt = ols_cluster(Y, X[:, None], [np.flatnonzero(days == x) for x in np.unique(days)])
        print(f"   {'正' if p else '负'} gamma：下一格对上一格的斜率 {bt[1]:+.3f}（t {tt[1]:+.2f}）")

    panel = pl.concat([pl.read_parquet(f).select("d", "t", "ret") for f in TIMING.glob("p2_*.parquet")
                       if f.stem[3:].isdigit() and len(f.stem) == 7 and f.stem[3:5] in ("12", "13", "14", "15") and f.stem[5:] in ("00", "10", "20", "30", "40", "50")])
    R = panel.pivot(on="t", index="d", values="ret")
    X = D.join(R, on="d", how="inner").filter(pl.col("1330").is_not_null())
    slots = [f"{t // 60:02d}{t % 60:02d}" for t in range(720, 931, 10)]
    out = []
    for r in X.iter_rows(named=True):
        avail = [s for s in slots if r.get(s) is not None]
        rnd = float(np.mean([r[s] for s in avail]))
        # R1
        pick = "1330"
        if r["pw"] and r["pw_pos"]:
            for t in range(720, 921, 10):
                if r.get(f"L{t}") is not None and r[f"L{t}"] <= r["pw"]:
                    nx = f"{(t + 10) // 60:02d}{(t + 10) % 60:02d}"
                    pick = nx if r.get(nx) is not None else "1330"
                    break
        r1 = r[pick]
        # R2
        if r.get("P810") is False:
            p2 = next((f"{t // 60:02d}{t % 60:02d}" for t in range(820, 931, 10) if r.get(f"P{t}") and r.get(f"{t // 60:02d}{t % 60:02d}") is not None), "1530")
            r2 = r.get(p2) if r.get(p2) is not None else r["1330"]
        else:
            r2 = r["1330"]
        r3 = 0.0 if r.get("P810") is False else r["1330"]
        out.append(dict(d=r["d"], base=r["1330"], rnd=rnd, R1=r1, R1hit=pick != "1330", R2=r2, R3=r3, neg=r.get("P810") is False,
                        hold=r.get("hold")))
    O_ = pl.DataFrame(out)
    print(f"\n== C 周五择时（{O_.height} 个周五，期权每笔收益率，市价、不设门槛）")
    for nm, s in (("全部", O_), ("IS", O_.filter(pl.col("d") <= spec.IS_END)), ("挂牌起", O_.filter(pl.col("d") >= date(2024, 4, 19)))):
        line = [f" [{nm}] n {s.height}  13:30 {s['base'].mean():.4f}  随机 {s['rnd'].mean():.4f}"]
        for k in ("R1", "R2", "R3"):
            mu, t = tstat((s[k] - s["base"]).to_numpy())
            mr, tr = tstat((s[k] - s["rnd"]).to_numpy())
            line.append(f"{k} {s[k].mean():.4f}（对 13:30 {mu:+.4f} t {t:+.2f}；对随机 {mr:+.4f} t {tr:+.2f}）")
        print("\n   ".join(line))
        print(f"   R1 触发 {int(s['R1hit'].sum())} 天；13:30 在负 gamma 区 {int(s['neg'].sum())} 天")

    print("\n== D 持有期：周五 13:30 在 flip 哪侧（2020 起全部周五；hold = 13:30 → 周二收盘，日 σ）")
    Dq = D.filter(pl.col("P810").is_not_null() & pl.col("hold").is_not_null())
    print(Dq.group_by("P810").agg(pl.len().alias("n"), pl.col("hold").mean().round(3), pl.col("hold").std().round(3).alias("sd"),
                                  pl.col("hold").quantile(0.05).round(2).alias("p5"), (pl.col("hold") < -1.5).mean().round(3).alias("<-1.5σ")).sort("P810"))
    print(O_.group_by("neg").agg(pl.len().alias("n"), pl.col("base").mean().round(4).alias("ret"), pl.col("base").quantile(0.05).round(3).alias("ret_p5"),
                                 (pl.col("base") < -0.3).sum().alias("大亏")).sort("neg"))


if __name__ == "__main__":
    main()
