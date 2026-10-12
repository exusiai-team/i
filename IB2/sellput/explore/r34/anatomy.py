"""#41 R34：只做 IWM 的 VS15M5XRS3I 盈亏拆解。
1. 按流 × IS / OOS × 年的损益、笔数、胜率、出场方式；
2. 按流 × 持有时段（复用 r30 anatomy.analyse：开仓边际 / 开仓日盘中 / 隔夜·周末跳空 / 持有日盘中 / 到期日盘中 / 到期残差）；
3. 定仓卡在哪一道：重跑一遍回测，记录每次开仓的比例张数、在场上限张数、尾部预算张数（与缓存的成交逐笔核对）；
4. 最大亏损逐笔与回撤段归因。
在 IB2/ 下运行：python -B sellput/explore/r34/anatomy.py [变体]（先 python -m scripts run <变体>）"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
sys.path.insert(0, str(IB2 / "sellput" / "explore" / "r30"))

from anatomy import CACHE, analyse, load_market  # noqa: E402
from scripts import spec  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.plugin import weekday as W  # noqa: E402
from strategy.vs15 import VS15  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
LAST: dict = {}
_max_loss, _tail_qty = W.max_loss, W.tail_qty


def _ml(legs, net):
    LAST["risk"] = r = _max_loss(legs, net)
    return r


def _tq(*a, **k):
    LAST["cap"] = c = _tail_qty(*a, **k)
    return c


class Rec(VS15):
    """原样跑，只记录每次走到定仓的开仓：比例张数、在场上限张数、尾部预算张数、最后成交张数。"""

    def reset(self):
        super().reset()
        self.log = []

    def _open(self, bt, s, at, sym=None):
        LAST.clear()
        book = bt.book
        ids0, eq, inplay = set(book.positions), book.equity(), book.inplay()
        super()._open(bt, s, at, sym)
        if "risk" not in LAST:
            return
        risk = LAST["risk"]
        new = set(book.positions) - ids0
        self.log.append({
            "day": bt.now.date(), "stream": s.name, "mult": self._mult, "prev_eq": bt.prev_equity, "risk": risk,
            "q_ratio": math.floor(self.tier.weights[s.name] * self._mult * bt.prev_equity / risk + 1e-9),
            "q_inplay": math.floor((spec.MAX_INPLAY * eq - inplay) / risk + 1e-9),
            "q_tail": LAST.get("cap"), "filled": book.positions[max(new)].qty if new else 0})


def sizing(name: str) -> pl.DataFrame:
    W.max_loss, W.tail_qty = _ml, _tq
    try:
        st = Rec(name)
        res = backtest(st, load_market([st]), spec.CAPITAL, "FULL")
    finally:
        W.max_loss, W.tail_qty = _max_loss, _tail_qty
    cached = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "trades.parquet")
    assert res.trades.select("tag", "qty", "pnl").equals(cached.select("tag", "qty", "pnl")), "重跑与缓存不一致"
    log = pl.DataFrame(st.log)
    big = 10 ** 9
    return log.with_columns(
        pl.col("q_tail").fill_null(big),
        pl.min_horizontal("q_ratio", "q_inplay", pl.col("q_tail").fill_null(big)).alias("q_final"),
    ).with_columns(
        pl.when(pl.col("q_tail") < pl.min_horizontal("q_ratio", "q_inplay")).then(pl.lit("tail"))
        .when(pl.col("q_inplay") < pl.col("q_ratio")).then(pl.lit("inplay")).otherwise(pl.lit("ratio")).alias("bind"),
        (pl.min_horizontal("q_ratio", "q_inplay", "q_tail") / pl.col("q_ratio")).alias("fill_frac"))


def md(t: pl.DataFrame) -> str:
    def f(x):
        return f"{x:,.0f}" if isinstance(x, float) and abs(x) >= 100 else (f"{x:.3f}" if isinstance(x, float) else str(x))
    return "\n".join(["| " + " | ".join(t.columns) + " |", "|" + "---|" * len(t.columns)] +
                     ["| " + " | ".join(f(x) for x in r) + " |" for r in t.iter_rows()])


def drawdowns(eq: pl.DataFrame, k=5) -> list[tuple]:
    """不重叠的前 k 个回撤段 (峰日, 谷日, 回撤)。"""
    d, e = eq["date"].to_list(), eq["equity"].to_list()
    out, used = [], set()
    peak = [0] * len(e)
    for i in range(1, len(e)):
        peak[i] = peak[i - 1] if e[peak[i - 1]] >= e[i] else i
    cands = sorted(range(len(e)), key=lambda i: e[i] / e[peak[i]])
    for i in cands:
        p = peak[i]
        if e[i] >= e[p] or any(j in used for j in range(p, i + 1)):
            continue
        out.append((d[p], d[i], e[i] / e[p] - 1))
        used |= set(range(p, i + 1))
        if len(out) == k:
            break
    return out


def main(name="VS15M5XRS3I"):
    OUT.mkdir(exist_ok=True)
    tr = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "trades.parquet")
    eq = pl.read_parquet(CACHE / f"{name}_FULL_25000" / "equity.parquet")
    peq = eq.select(pl.col("date"), pl.col("equity").shift(1).alias("eq0"))
    tr = tr.with_columns(pl.when(pl.col("opened").dt.date() <= spec.IS_END).then(pl.lit("IS")).otherwise(pl.lit("OOS")).alias("sample"),
                         pl.col("opened").dt.year().alias("year"), pl.col("closed").dt.date().alias("cday"))
    tr = tr.join(peq, left_on="cday", right_on="date", how="left").with_columns((pl.col("pnl") / pl.col("eq0")).alias("pct"))
    lines = [f"# R34：{name} 盈亏拆解", ""]

    by = (tr.group_by("tag", "sample").agg(pl.len().alias("n"), pl.col("pnl").sum().alias("pnl"),
                                         (pl.col("pnl") > 0).mean().alias("win"), pl.col("pnl").min().alias("worst"),
                                         pl.col("pct").sum().alias("sum_pct"), pl.col("pct").min().alias("worst_pct"))
          .sort("tag", "sample"))
    lines += ["## 1. 按流 × 段", "", md(by), ""]
    yr = tr.pivot(on="year", index="tag", values="pct", aggregate_function="sum").sort("tag")
    lines += ["## 按流 × 年（单笔损益 / 前一日权益 之和）", "", md(yr), ""]
    ex = tr.group_by("tag", "exit").agg(pl.len().alias("n"), pl.col("pnl").sum().alias("pnl")).sort("tag", "exit")
    lines += ["## 出场方式", "", md(ex), ""]

    seg = []
    for tag in tr["tag"].unique().sort():
        u = "SPY" if tag.startswith("spy") else "IWM"
        f, audit = analyse(name, u, tag, u)
        print(tag, audit)
        seg.append(f)
    seg = pl.concat(seg)
    seg.write_parquet(OUT / "phase_rows.parquet")
    tags = tr.select("id", "tag")
    seg = seg.join(tags, on="id")
    ph = seg.group_by("tag", "sample", "phase").agg(pl.col("amount").sum()).pivot(on="phase", index=["tag", "sample"], values="amount").sort("tag", "sample")
    lines += ["## 2. 按流 × 持有时段（美元；fri_intraday = 开仓到开仓日收盘，mon_day = 中间持有日盘中）", "", md(ph.fill_null(0.0)), ""]

    sz = sizing(name)
    sz.write_parquet(OUT / "sizing.parquet")
    b = (sz.filter(pl.col("q_ratio") > 0).group_by("stream", "bind")
         .agg(pl.len().alias("n"), pl.col("fill_frac").mean().alias("mean_frac")).sort("stream", "bind"))
    lines += ["## 3. 定仓卡在哪一道（走到定仓的开仓次数；mean_frac = 最后张数 / 比例张数）", "", md(b), ""]

    # 4. 最大亏损
    sz2 = sz.select(pl.col("day"), pl.col("stream").alias("tag"), "q_ratio", "q_inplay", "q_tail", "bind", "mult")
    lo = (tr.with_columns(pl.col("opened").dt.date().alias("day")).join(sz2, on=["day", "tag"], how="left")
          .sort("pct").head(20))
    sp = seg.group_by("id").agg(pl.struct("phase", "amount").alias("ph"))
    lo = lo.join(sp, on="id", how="left").with_columns(
        pl.col("ph").map_elements(lambda xs: "; ".join(f"{x['phase']}:{x['amount']:+.0f}" for x in xs if abs(x["amount"]) >= 50),
                                  return_dtype=pl.String).alias("path"))
    lines += ["## 4. 最大亏损 20 笔（pct = 损益 / 平仓前一日权益）", "",
              md(lo.select("opened", "closed", "tag", "qty", "q_ratio", "q_tail", "bind", "open_net", "pnl", "pct", "exit", "path")), ""]

    rows = []
    for p, t, dd in drawdowns(eq):
        x = tr.filter((pl.col("cday") > p) & (pl.col("cday") <= t)).group_by("tag").agg(pl.col("pnl").sum(), pl.len().alias("n"))
        rows.append({"peak": p, "trough": t, "dd": dd, **{r["tag"]: r["pnl"] for r in x.iter_rows(named=True)}})
    lines += ["## 5. 前 5 个回撤段（段内平仓的各流损益）", "", md(pl.DataFrame(rows).fill_null(0.0)), ""]
    (OUT / f"report_{name}.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main(*sys.argv[1:])
