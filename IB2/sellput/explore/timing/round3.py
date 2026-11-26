"""专题二 第三轮 #1：周一流（周一 → 周二）按周末跳空择时。第二轮发现周末跌后周一盘中倾向反弹（round2.py B，t −2.5），
推出：跌后早上卖（反弹前、价低）更好。面板 = panel2.py P2_MON=1（2024-04 起、市价、每 10 分钟一笔）。
g = ln(周一 08:00 盘前 / 周五收盘) / σd（σd = 截至周五的 20 日已实现日波动）。事先写定的规则：g ≤ −0.5 就 10:00 卖，否则 13:30。
在 IB2/ 下运行：python -B sellput/explore/timing/round3.py"""
import math
import sys
from datetime import date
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
AM = ["0940", "0950", "1000", "1010", "1020", "1030"]


def gaps() -> pl.DataFrame:
    b = (hive.scan("ohlc_1m", "IWM", date(2024, 4, 1), date(2026, 9, 30))
         .select(pl.col("time_key").str.to_datetime("%Y-%m-%d %H:%M:%S").alias("ts"), "close")
         .with_columns(pl.col("ts").dt.date().alias("d"), pl.col("ts").dt.strftime("%H:%M").alias("hm"))
         .filter(pl.col("hm") == "08:00").collect())
    pre = dict(zip(b["d"].to_list(), b["close"].to_list()))
    cl = daily("IWM").select("date", "close").sort("date")
    dts, c = cl["date"].to_list(), cl["close"].to_numpy()
    rows = []
    for i in range(22, len(dts)):
        d = dts[i]
        if d.weekday() != 0 or d not in pre:
            continue
        sd = float(np.std(np.diff(np.log(c[i - 21:i])), ddof=1))
        rows.append(dict(d=d, g=math.log(pre[d] / c[i - 1]) / sd))
    return pl.DataFrame(rows)


def main():
    x = pl.concat([pl.read_parquet(p) for p in OUT.glob("p2mon_*.parquet")], how="diagonal_relaxed")
    w = x.pivot(on="t", index="d", values="ret").join(gaps(), on="d", how="inner")
    w = w.drop_nulls(AM + ["1330"])
    w = w.with_columns(pl.mean_horizontal(AM).alias("am"))
    print(f"{w.height} 个周一（2024-04 起），各组 早上（09:40–10:30 平均）/ 10:00 − 13:30 的配对差")
    for lab, f in (("跳空 ≤ −0.5σ", pl.col("g") <= -0.5), ("−0.5 – 0.5", pl.col("g").is_between(-0.5, 0.5, closed="right")),
                   ("跳空 > 0.5σ", pl.col("g") > 0.5)):
        s = w.filter(f)
        if s.height < 3:
            continue
        print(f"  {lab}: n {s.height}  早上 − 13:30 {tstat((s['am'] - s['1330']).to_numpy())}  10:00 − 13:30 {tstat((s['1000'] - s['1330']).to_numpy())}")
    X, Y = w["g"].to_numpy(), (w["am"] - w["1330"]).to_numpy()
    Xc = X - X.mean()
    b = (Xc * (Y - Y.mean())).sum() / (Xc ** 2).sum()
    se = math.sqrt(((Y - Y.mean() - b * Xc) ** 2).sum() / (len(X) - 2) / (Xc ** 2).sum())
    print(f"  早上 − 13:30 对 g 的斜率 {b:+.4f}  t {b / se:+.2f}（预期为负：跌得越多早上卖越好）")
    rule = np.where(w["g"].to_numpy() <= -0.5, w["1000"].to_numpy(), w["1330"].to_numpy())
    print(f"  规则（g ≤ −0.5 → 10:00，否则 13:30）− 固定 13:30：{tstat(rule - w['1330'].to_numpy())}")
    slots = sorted(c for c in w.columns if c.isdigit())
    print("  各时刻均值（全部周一）：", " ".join(f"{c}:{w[c].mean():+.3f}" for c in slots if c in ("0940", "1000", "1030", "1100", "1200", "1300", "1330", "1400", "1500", "1530")))
    down = w.filter(pl.col("g") <= -0.5).sort("d")
    print("  跳空 ≤ −0.5σ 的逐个：", down.select("d", pl.col("g").round(2), pl.col("1000").round(3), pl.col("1330").round(3)).to_dicts())


def engine():
    """IWMWG60 只改周一流：盘前跳空 ≤ −0.5σ 的周一 10:00 开（限价照现行挂 29 分钟），其余 13:30；限价 / 市价两版，对 IWMWG60 报硬规矩与换回 10 天。"""
    from dataclasses import replace
    from datetime import datetime, time, timedelta
    sys.path.insert(0, str(IB2 / "sellput" / "explore" / "legs"))
    from scripts import spec
    from scripts.__main__ import load_market
    from scripts.engine.backtest import backtest
    from scripts.engine.market import Need
    from scripts.plugin import weekday
    from strategy.iwmw import IWMW
    from full import seg
    early = set(gaps().filter(pl.col("g") <= -0.5)["d"].to_list())
    MON1 = "iwm_mon1_d25_w2"

    class MonEarly(IWMW):
        CAPX = 1.0                               # 跳空 ≤ −0.5σ 的周一，尾部上限 × CAPX（第三轮 #2）

        def _start_day(self, bt):
            super()._start_day(bt)
            if self.CAPX != 1.0 and bt.now.date() in early and self._caps is not None:
                self._caps = tuple(c * self.CAPX for c in self._caps)

        def needs(self):
            return {"IWM": Need(14, (time(10, 0), time(13, 30), weekday.EXPIRY_CHECK))}

        def times(self, day):
            return time(10, 0), time(13, 30), weekday.EXPIRY_CHECK, spec.MARKET_CLOSE

        def on_time(self, bt):
            self._bt = bt
            t, now = bt.now.date(), bt.now.time()
            if self._day != t:
                self._start_day(bt)
            if now == weekday.EXPIRY_CHECK:
                self._expiry(bt, minute=True)
            for s in self.streams:
                if s.weekday != t.weekday():
                    continue
                want = time(10, 0) if (s.name == MON1 and t in early) else time(13, 30)
                if want == now:
                    weekday.LIMIT_TILL["IWM"] = (datetime.combine(t, now) + timedelta(minutes=29)).time()
                    self._open(bt, s, now)
            if now == spec.MARKET_CLOSE:
                self._expiry(bt, minute=False)
                self._exits(bt)
    out = {}
    for mkt in (False, True):
        for name, cls in (("BASE", IWMW), ("MONE", MonEarly), ("MONE15", type("M15", (MonEarly,), {"CAPX": 1.5}))):
            t = IWMW.VARIANTS["IWMWG60"]
            t = replace(t, entry=None) if mkt else t
            st = type(name, (cls,), {"VARIANTS": {name: t}})(name)
            res = backtest(st, load_market([st]), spec.CAPITAL, (spec.S0, spec.DATA_END))
            weekday.LIMIT_TILL["IWM"] = time(13, 59)
            out[(mkt, name)] = res
            f, i, o = seg(res.equity, spec.S0, spec.DATA_END), seg(res.equity, spec.S0, spec.IS_END), seg(res.equity, *spec.OOS)
            print(f"  {'市价' if mkt else '限价'} {name}: FULL {f['cagr']:.1%} / {f['mdd']:.1%} / {f['calmar']:.2f}  "
                  f"IS {i['cagr']:.1%} / {i['mdd']:.1%}  OOS {o['cagr']:.1%} / {o['mdd']:.1%}")
        for nm in ("MONE", "MONE15"):
            swap10(out[(mkt, nm)].equity, out[(mkt, "BASE")].equity, nm, spec)


def swap10(a, b, nm, spec):
    if True:
        j = a.join(b, on="date", suffix="_b").sort("date")
        ra = j["equity"].pct_change().fill_null(0).to_numpy()
        rb = j["equity_b"].pct_change().fill_null(0).to_numpy()
        d = ra - rb
        idx = np.r_[np.argsort(d)[-10:], np.argsort(d)[:10]]
        rs = ra.copy()
        rs[idx] = rb[idx]
        eq = np.cumprod(1 + rs) * spec.CAPITAL
        yrs = ((j["date"][-1] - j["date"][0]).days + 1) / spec.YEAR_DAYS
        cagr = (eq[-1] / spec.CAPITAL) ** (1 / yrs) - 1
        mdd = float(np.min(eq / np.maximum.accumulate(eq) - 1))
        print(f"    换回 10 天后 {nm}：{cagr:.1%} / {mdd:.1%} / {cagr / -mdd:.2f}")


if __name__ == "__main__":
    main()
    if sys.argv[1:] == ["engine"]:
        engine()
