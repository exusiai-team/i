"""E1 账户层：按权利金厚度逐笔定仓（issue #41 探索轮）。逐笔检验见 e1_richness.py。

cr = 开仓净权利金 / 每张最大亏损（开仓时已知）。阈值与中位数都只用 IS 段（t0 ≤ IS_END）的候选成交、按流算（RUTW 补位并入原流），
之后原样用到 OOS / FWD。事先定两个规则，不调参：
  skip  cr ≤ 该流 IS 下三分位 → 不开（倍数 0），其余 1
  lin   倍数 = clip(cr / 该流 IS 中位数, 0.5, 1.5)
第二批（看到 skip / lin 在高波动时重新加杠杆、和 V 系定仓打架之后加的，同样不调参）：先在每条流的 IS 上回归 log cr = a + b·log rv20，
残差按 IS 标准差标准化成 z（"扣掉波动水平之后的厚度"，与 rv 相关 −0.004）：
  rskip z ≤ 该流 IS 下三分位 → 不开
  rlin  倍数 = clip(1 + 0.5·z, 0.5, 1.5)
其余（比例、V 系定仓、尾部上限、额度顺序）全不变；尾部预算照样约束，同跌 12% 仍钉在带上限。
各段从 $25k 起步（同 s26）；同跌 3% / 12% 用 IS 内在场仓位（同 s26.tail_is）。
用法（intraday 目录）：THETADATA_TIER=value python -B e1_account.py → out/e1_account.csv
"""
import math
import os

os.environ["U_EXEC"] = "L"
import e1_richness as E  # noqa: E402

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402

LS, U, W, OUT = E.LS, E.U, E.W, E.OUT
TIERS = ("VS15", "V15", "V2", "VS1", "L2")
CAP = float(os.environ.get("E1_CAP", 25_000))   # $25k 下 SPY 周四一张就占权益 14%（最高 27%），定仓细化被整数张淹没，要另看 $1M
RULES = tuple(os.environ.get("E1_RULES", "base,skip,lin,rskip,rlin").split(","))


def thresholds(tier):
    d = E.trades(tier).filter(pl.col("seg") == "IS")
    q = d.group_by("stream").agg(q1=pl.col("cr").quantile(1 / 3), med=pl.col("cr").median())
    out = {r["stream"]: [r["q1"], r["med"]] for r in q.iter_rows(named=True)}
    for s, g in d.filter(pl.col("rv").is_not_null()).group_by("stream"):
        X = np.column_stack([np.ones(g.height), np.log(g["rv"].to_numpy())])
        y = np.log(g["cr"].to_numpy())
        b = np.linalg.lstsq(X, y, rcond=None)[0]
        e = y - X @ b
        sd = e.std(ddof=1)
        out[s[0]] += [b[0], b[1], sd, float(np.quantile(e / sd, 1 / 3))]
    return out


def scaler(rule, th):
    if rule == "base":
        return None

    rv = U.rv_prev()

    def f(tr):
        q1, med, a, b, sd, zq1 = th[tr.info["stream"].replace("~rutw", "")]
        cr = -tr.cost0 / tr.risk
        if rule == "skip":
            return 0.0 if cr <= q1 else 1.0
        if rule == "lin":
            return min(max(cr / med, 0.5), 1.5)
        if tr.t0 not in rv:
            return 1.0
        z = (math.log(cr) - a - b * math.log(rv[tr.t0])) / sd
        if rule == "rskip":
            return 0.0 if z <= zq1 else 1.0
        return min(max(1 + 0.5 * z, 0.5), 1.5)
    return f


def run(tier, ts, win):
    w, scen, caps, gates = LS["cur_spec"](tier)
    cal = LS["cal_of"](*win)
    return U.run(w, scen, caps, 0.5, CAP, gates=gates, cal=cal, size=U.vol_size(tier), cap_scale=U.cap_scale(tier),
                 trade_scale=ts), cal


def stats(eq):
    v = np.concatenate([[1.0], eq["equity"].to_numpy()])
    yrs = (eq["date"][-1] - eq["date"][0]).days / 365.25
    dd = float((v / np.maximum.accumulate(v) - 1).min())
    cagr = v[-1] ** (1 / yrs) - 1
    return cagr, dd


def tail_is(tier, ts):
    import u_readme as UR
    (eq, done, sym), cal = run(tier, ts, (W.S0, W.IS_END))
    v = eq["equity"].to_numpy() * CAP
    prev = dict(zip(cal, np.concatenate([[CAP], v[:-1]])))
    per = [UR.book_worst(done, cal, U.spot(), sym, [(x, x) for x in (0.03, 0.12)], prev, wd) for wd in (0, 3, 4)]
    return min(x[0] for x in per), min(x[1] for x in per)


if __name__ == "__main__":
    rows = []
    for tier in TIERS:
        th = thresholds(tier)
        for rule in RULES:
            ts = scaler(rule, th)
            row = dict(tier=tier, rule=rule)
            for seg, win in (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END))):
                (eq, done, _), _ = run(tier, ts, win)
                c, d = stats(eq)
                row |= {f"{seg}_cagr": c, f"{seg}_dd": d, f"{seg}_calmar": c / -d, f"{seg}_n": len(done)}
            fwd = run(tier, ts, W.SEGMENTS["FWD"])[0][0]["equity"]
            row["FWD_ret"] = float(fwd[-1] - 1)
            row["tail3"], row["tail12"] = tail_is(tier, ts)
            row["score"] = row["IS_cagr"] / -row["tail12"]
            rows.append(row)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in row.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / f"e1_account{os.environ.get('E1_SFX', '')}.csv")
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("tier", "rule", *[pl.col(c).round(3) for c in df.columns if c not in ("tier", "rule") and not c.endswith("_n")]))
