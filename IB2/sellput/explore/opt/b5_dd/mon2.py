"""iwm_mon2（周一→周三、2% 宽）在 B4 四段深回撤里都出现。测：宽 4%（同一最大亏损预算）、权重 ×0.5、删除；
每种再乘 k ∈ {1.00, 1.04, 1.08, 1.12} 放大全部权重。对照 B4（12 条件）与 B4 族（B4 × 0.80–1.20）前沿。写 out/mon2.csv。"""
from __future__ import annotations

import socket
import sys
from dataclasses import replace
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
sys.path.insert(0, str(HERE.parent / "b2_gate_research"))
sys.path.insert(0, str(HERE.parent))
import gate_lib as gl  # noqa: E402
import strategy as S  # noqa: E402
import tail  # noqa: E402


def build_w4(off, slip):
    """iwm_mon2 的 4% 宽版本：原始缓存缺失时用 final.gen_trades 离线从本地数据生成（网络已被 Offline 阻断）。"""
    s = S.Stream("iwm_mon2_w4", "IWM", 0, 2, 0.20, 0.04, None)
    sp = S.backtest_spec(s)
    import importlib
    import final
    importlib.reload(final)                       # 取回未被 Offline 替换的 gen_trades
    raw = final.gen_trades(sp["cfg"], slip)
    gate, sig = final.ENTRY[sp["entry"]], final._sig()
    return s, [x for x in raw if x.t0 in sig and gate(sig[x.t0]) and S.fomc_ok(s, x.t0, x.legs[0].exp)]


def main():
    OUT.mkdir(exist_ok=True)
    off = gl.Offline()
    patched, unpatched = S._FOMC, frozenset(S._FOMC - {gl.FOMC_PATCH})
    sym = {n: S.STREAMS[n].sym for n in S.STREAMS}
    sym["iwm_mon2_w4"] = "IWM"
    spot = {s: {r["date"]: float(r["close"]) for r in off.yf_daily(s).iter_rows(named=True)} for s in ("IWM", "SPY")}
    cal = off.calendar()
    caps = S.TAIL_CAP["B4"]
    rows = []
    for basis in ("readme", "patched"):
        for slip in (0.5, 1.0):
            S._FOMC = patched if basis == "patched" else unpatched
            off.tier = S.TIERS["B4"]
            off._streams_cache.pop(slip, None)
            b4 = off.flatten(off.load_streams(slip))
            off._streams_cache.pop(slip, None)
            _, w4 = build_w4(off, slip)
            S._FOMC = patched
            w4 = [x for x in w4 if cal[0] <= x.t0 and x.dates[-1] <= cal[-1]]
            wm2 = S.TIERS["B4"]["iwm_mon2"] / 0.1
            w4 = [replace(x, info={"w": wm2, "stream": "iwm_mon2_w4"}) for x in w4]

            def scaled(trs, k):
                return [replace(x, info={**x.info, "w": x.info["w"] * k}) for x in trs]

            def with_mon2(kind):
                if kind == "w4":                        # 放在原 iwm_mon2 的位置（周一最后）
                    out = []
                    for x in b4:
                        if x.info["stream"] == "iwm_mon2":
                            continue
                        out.append(x)
                    i = max(j for j, x in enumerate(out) if x.info["stream"] == "iwm_mon1_w4") + 1
                    return out[:i] + w4 + out[i:]
                if kind == "half":
                    return [replace(x, info={**x.info, "w": x.info["w"] * 0.5}) if x.info["stream"] == "iwm_mon2" else x for x in b4]
                if kind == "drop":
                    return [x for x in b4 if x.info["stream"] != "iwm_mon2"]
                return b4

            for cap in (25_000, 100_000, 1_000_000):
                def run(trs):
                    eq = tail.portfolio_tail(trs, cal, 0.1, cap, spot, sym, S.TAIL_SCEN, caps)[0]
                    r = off.report(eq.with_columns(pl.col("equity") / cap))
                    return r["cagr"], r["dd"], r["REP"]
                base = run(b4)
                fam = [run(scaled(b4, k)) for k in (0.8, 0.84, 0.88, 0.92, 0.96, 1.04, 1.08, 1.12, 1.16, 1.2)]
                for kind in ("w4", "half", "drop"):
                    for k in (1.0, 1.04, 1.08, 1.12):
                        c, d, rep = run(scaled(with_mon2(kind), k))
                        dominated = any(fc >= c and fd >= d for fc, fd, _ in fam + [base])
                        rows.append(dict(cand=f"{kind}_k{k}", basis=basis, slip=slip, capital=cap, dcagr=(c - base[0]) * 100,
                                         ddd=(d - base[1]) * 100, drep=(rep - base[2]) * 100,
                                         dual=c > base[0] and d > base[1], efficient=not dominated))
    df = pl.DataFrame(rows)
    df.write_csv(OUT / "mon2.csv")
    pl.Config.set_tbl_rows(30)
    print(df.group_by("cand").agg(pl.col("dual").sum().alias("n_dual"), pl.col("efficient").sum().alias("n_eff"),
                                  pl.col("dcagr").median().round(1).alias("med_dcagr"), pl.col("dcagr").min().round(1).alias("min_dcagr"),
                                  pl.col("ddd").median().round(2).alias("med_ddd"), pl.col("ddd").min().round(2).alias("min_ddd"),
                                  pl.col("drep").median().round(0).alias("drep")).sort("cand"))


if __name__ == "__main__":
    main()
