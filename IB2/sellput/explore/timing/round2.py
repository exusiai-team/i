"""专题二 第二轮头脑风暴的机制检验（研究层）。
A  周五单逐段损益（头脑风暴 2，决定 3 / 4 值不值得做）：panel2 的 13:30 市价单（周二到期挂牌后、周五 → 周二），
   用真实 1 分钟报价取价差中间价：周一 09:45、周一 15:59；周二结算按引擎成交的 pnl 倒推。每段 ÷ 每组最大亏损：
     wkend = 权利金 − 周一 09:45 平仓中间价   mon = 周一 09:45 → 15:59   tue = 周一收盘 → 到期
   另报"周一 09:45 按对手价平掉"对比"拿到期"的差（= 头脑风暴 3）。
B  周一盘前用 IWM 股票对冲（头脑风暴 5 的可执行版；本地没有期货）：1 分钟 K 线含盘前，2020 起每个周末，
   g = ln(周一 08:00 / 周五收盘) / σd；之后 r_mon = 08:00 → 周一收盘、r_tue = 08:00 → 周二收盘（日σ）。
   斜率 > 0 = 跳空后延续（盘前对冲有用），< 0 = 回归（对冲会亏）。
在 IB2/ 下运行：python -B sellput/explore/timing/round2.py"""
import math
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "download"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hive  # noqa: E402
from yfdata import daily  # noqa: E402
from plan_eval import tstat  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
LISTED = date(2024, 4, 19)


def spread_mid(q: pl.DataFrame, E: date, Ks: float, Kl: float, d: date, hm: time):
    """d 当天 hm 及以前最后一个有效报价的价差中间价与对手价（买回成本）；缺报价为 None。"""
    ts = datetime.combine(d, hm)
    out = {}
    for k in (Ks, Kl):
        r = (q.filter((pl.col("strike") == k) & (pl.col("ts") <= ts) & (pl.col("ts") >= ts - timedelta(minutes=15))
                      & (pl.col("bid") >= 0) & (pl.col("ask") > 0)).sort("ts").tail(1))
        if not r.height:
            return None
        out[k] = (float(r["bid"][0]), float(r["ask"][0]))
    (bs, as_), (bl, al) = out[Ks], out[Kl]
    return (as_ + bs) / 2 - (al + bl) / 2, as_ - bl


def part_a():
    x = pl.read_parquet(OUT / "p2_1330.parquet").filter((pl.col("d") >= LISTED) & pl.col("stream").str.contains("fri2"))
    cal = daily("IWM")["date"].to_list()
    rows = []
    for r in x.iter_rows(named=True):
        E = r["expiration"]
        i = cal.index(r["d"])
        mon = cal[i + 1]
        if mon >= E:
            continue
        q = (hive.scan("option_quote_1m", "IWM", mon, mon)
             .filter((pl.col("expiration") == E.isoformat()) & (pl.col("right") == "PUT") & pl.col("strike").is_in([r["Ks"], r["Kl"]]))
             .select(pl.col("timestamp").dt.replace_time_zone(None).alias("ts"), "strike", "bid", "ask")
             .filter(pl.col("ts").dt.date() == mon).collect())
        a, b = spread_mid(q, E, r["Ks"], r["Kl"], mon, time(9, 45)), spread_mid(q, E, r["Ks"], r["Kl"], mon, time(15, 59))
        if a is None or b is None:
            continue
        credit = -r["open_net"]
        rk = r["risk"] / 100
        final = credit - r["pnl"] / (r["qty"] * 100)            # 到期（含 15:50 买回）的每组成本，佣金并进来
        rows.append(dict(d=r["d"], wkend=(credit - a[0]) / rk, mon=(a[0] - b[0]) / rk, tue=(b[0] - final) / rk,
                         total=r["ret"], close945=(credit - a[1]) / rk - r["ret"]))
    s = pl.DataFrame(rows)
    print(f"A 周五单逐段（{s.height} 笔，2024-04 起，每段 ÷ 每组最大亏损；中间价口径，合计 ≈ total）")
    for c in ("wkend", "mon", "tue", "total"):
        print(f"   {c:6s} {tstat(s[c].to_numpy())}")
    big = s.filter(pl.col("total") < -0.2)
    print(f"   亏 > 20% 的 {big.height} 笔：", big.select("d", *[pl.col(c).round(3) for c in ("wkend", "mon", "tue", "total")]).to_dicts())
    print(f"   周一 09:45 按对手价平 − 拿到期：{tstat(s['close945'].to_numpy())}")
    up = s.filter(pl.col("wkend") > 0)
    print(f"   其中周末已赚的 {up.height} 笔：平 − 拿 {tstat(up['close945'].to_numpy())}")


def part_b():
    b = (hive.scan("ohlc_1m", "IWM", date(2020, 1, 1), date(2026, 9, 30))
         .select(pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S").alias("ts"), "close")
         .with_columns(pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.strftime("%H:%M").alias("hm"))
         .filter(pl.col("hm").is_in(["08:00", "16:00"])).collect())
    p = {(d, hm): c for d, hm, c in b.select("d", "hm", "close").iter_rows()}
    cl = daily("IWM").select("date", "close").sort("date")
    dts, c = cl["date"].to_list(), cl["close"].to_numpy()
    rows = []
    for i in range(22, len(dts) - 2):
        f, m = dts[i], dts[i + 1]
        if f.weekday() != 4 or (m - f).days != 3:
            continue
        s8, sf = p.get((m, "08:00")), p.get((f, "16:00"))
        if s8 is None or sf is None:
            continue
        sd = float(np.std(np.diff(np.log(c[i - 20:i + 1])), ddof=1))
        rows.append(dict(d=m, g=math.log(s8 / sf) / sd, r_mon=math.log(c[i + 1] / s8) / sd, r_tue=math.log(c[i + 2] / s8) / sd))
    s = pl.DataFrame(rows)
    print(f"\nB 周一盘前跳空后（{s.height} 个周末，2020 起）：g = 周五收盘 → 周一 08:00（日σ）")
    for y in ("r_mon", "r_tue"):
        X, Y = s["g"].to_numpy(), s[y].to_numpy()
        Xc = X - X.mean()
        beta = (Xc * (Y - Y.mean())).sum() / (Xc ** 2).sum()
        se = math.sqrt(((Y - Y.mean() - beta * Xc) ** 2).sum() / (len(X) - 2) / (Xc ** 2).sum())
        print(f"   {y}: 斜率 {beta:+.3f}  t {beta / se:+.2f}")
    for lo, hi in ((-9, -1.0), (-1.0, -0.5), (-0.5, 0.5), (0.5, 9)):
        g = s.filter((pl.col("g") > lo) & (pl.col("g") <= hi))
        print(f"   g ∈ ({lo}, {hi}]  n {g.height:3d}  r_mon {g['r_mon'].mean():+.3f}  r_tue {g['r_tue'].mean():+.3f}")


def part_c():
    """头脑风暴 4：周一收盘时离短腿的距离 dist = ln(周一收盘 / 短腿) / σd，对比"周一 15:59 按对手价平"与"拿到期"。
    仓位 = IWMWG60 市价版 13:30 的周五流与周一流（都在周一收盘在场、周二到期），2024-04 起。"""
    cal = daily("IWM").select("date", "close").sort("date")
    dts, cl = cal["date"].to_list(), cal["close"].to_numpy()
    tr = (pl.read_parquet(OUT / "trades_mkt_1330.parquet")
          .with_columns(pl.col("opened").dt.date().alias("d"), pl.col("legs").str.extract(r"P([\d.]+);").cast(pl.Float64).alias("Ks"),
                        pl.col("legs").str.extract(r";\+1IWM\d{6}P([\d.]+)").cast(pl.Float64).alias("Kl")))
    rows = []
    for r in tr.iter_rows(named=True):
        E = r["expiration"]
        i = dts.index(E) - 1                     # 到期前一交易日（周一）
        mon = dts[i]
        if mon < r["d"] or (r["closed"].date() < E):
            continue                             # 周一之前已平（停损）的不算
        q = (hive.scan("option_quote_1m", "IWM", mon, mon)
             .filter((pl.col("expiration") == E.isoformat()) & (pl.col("right") == "PUT") & pl.col("strike").is_in([r["Ks"], r["Kl"]]))
             .select(pl.col("timestamp").dt.replace_time_zone(None).alias("ts"), "strike", "bid", "ask")
             .filter(pl.col("ts").dt.date() == mon).collect())
        b = spread_mid(q, E, r["Ks"], r["Kl"], mon, time(15, 59))
        if b is None:
            continue
        credit, rk = -r["open_net"], r["risk"] / 100
        final = credit - r["pnl"] / (r["qty"] * 100)
        sd = float(np.std(np.diff(np.log(cl[i - 20:i + 1])), ddof=1))
        rows.append(dict(d=mon, s=r["tag"][4:8], dist=math.log(cl[i] / r["Ks"]) / sd,
                         close_minus_hold=(final - b[1]) / rk, tue=(b[0] - final) / rk))
    s = pl.DataFrame(rows).with_columns(pl.when(pl.col("d") <= date(2025, 9, 24)).then(pl.lit("IS")).otherwise(pl.lit("OOS")).alias("seg"))
    print(f"\nC 周一收盘在场、周二到期的仓位 {s.height} 笔（{s['d'].n_unique()} 个周一）：按周一收盘离短腿的距离（日σ）")
    print("   close_minus_hold > 0 = 周一收盘按对手价平更好；tue = 周一收盘 → 到期的中间价损益（÷ 最大亏损）")
    edges = [-9, 0, 0.5, 1.0, 2.0, 99]
    out = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        g = s.filter((pl.col("dist") > lo) & (pl.col("dist") <= hi))
        if not g.height:
            continue
        v = g["close_minus_hold"].to_numpy()
        out.append(dict(bin=f"({lo}, {hi}]", n=g.height, mondays=g["d"].n_unique(), tue=round(float(g["tue"].mean()), 4),
                        tue_loss_rate=round(float((g["tue"] < -0.1).mean()), 3), close_minus_hold=round(float(v.mean()), 4),
                        t=round(float(v.mean() / v.std(ddof=1) * math.sqrt(len(v))), 2) if len(v) > 2 else None,
                        IS=round(float(g.filter(pl.col("seg") == "IS")["close_minus_hold"].mean() or 0), 4),
                        OOS=round(float(g.filter(pl.col("seg") == "OOS")["close_minus_hold"].mean() or 0), 4)))
    print(pl.DataFrame(out))
    near = s.filter(pl.col("dist") <= 0.5).sort("d")
    print("   离短腿 ≤ 0.5σ 的逐笔：", near.select("d", "s", pl.col("dist").round(2), pl.col("tue").round(3),
                                              pl.col("close_minus_hold").round(3)).to_dicts())


if __name__ == "__main__":
    if sys.argv[1:] == ["c"]:
        part_c()
    else:
        part_b()
        part_a()
        part_c()
