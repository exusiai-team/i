"""口径 U 重跑 TQQQ 跨标的复核（e29_tqqq_final.py）：真实 ThetaData TQQQ put EOD（本地缓存，2023-06 → 2026-08），不联网、不合成。

问题："TQQQ 真实数据三段较差段 Sharpe 只有 0.3–0.5，加进来会稀释 SOXL 的 VRP 优势"——这条在 U 的到期处理下还成立吗？
方法：e29 的候选 / 三段 / VRP 门槛原样（VRP >= 0.10 / 0.15；旧 FINAL 14d tp.5 .10、新 21d tp.7 .05 / .10、CSP 48%），每个各跑 old（不处理到期）与 U（apply_u）。
  old 行应逐值复现 e29。TQQQ 拆股日附近的开仓被 trades_for 跳过（_base 的拆股规则）。
输出：u2_tqqq.csv
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_tqqq.py > u2_tqqq.log 2>&1
"""
from u2_common import *

t = "TQQQ"
end = date(2026, 8, 31)
daily, q, feats, ch = load_local(t, end=end)
chz = with_zero_strike(ch)
per = {"P0": P0, "DEV": SP.DEV, "REP": (SP.REPORT[0], end)}
NEW = replace(SP.FINAL, dte=(18, 21, 25), tp=0.7, long_delta=0.05, risk=0.04, max_risk=0.20)
OLD14 = replace(SP.FINAL, dte=(11, 14, 18), tp=0.5, long_delta=0.10, risk=0.04, max_risk=0.20)    # e29 当时的 SP.FINAL（14 天 / 止盈 50% / 0.10Δ）；SP.FINAL 之后改成了 21 天 / 0.7，须写全
CAND = {"old FINAL 14d tp.5 .10": (OLD14, False),
        "new 21d tp.7 .05": (NEW, False),
        "new 21d tp.7 .10": (replace(NEW, long_delta=0.10), False),
        "CSP 21d tp.7 (48%)": (replace(NEW, long_delta=0.0, min_vol_long=0, risk=0.12, max_risk=0.48), True)}


def eval_u(chain, sp, allow, u, csp):
    out, zones = {}, {}
    for k, pr in per.items():
        f, paths = trades_for(chain, daily, feats, sp, None, *pr, ticker=t, csp=csp, allow=allow)
        days = daily.filter(pl.col("date").is_between(*pr))["date"].to_list()
        if f.is_empty():
            out |= {f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"sh_{k}": np.nan, f"n_{k}": 0}
            continue
        if u:
            f = apply_u(f, daily, ch, sp.slip, sp.fee, csp=csp)
            zones[k] = {z: int(n) for z, n in f.filter(pl.col("zone").is_not_null()).group_by("zone").len().iter_rows()}
        eq, acct, m = account([(f, paths)], days, sp, 25_000.0, True)
        out |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
    shs = [out[f"sh_{k}"] for k in per]
    out["sh_min"] = float(np.nanmin(shs)) if not all(np.isnan(shs)) else np.nan
    out["zones"] = str(zones) if zones else ""
    return out


rows = []
for vr in (0.10, 0.15):
    al = allow_by(feats, pl.col("vrp") >= vr)
    for cn, (sp, csp) in CAND.items():
        for u, b in ((False, "old"), (True, "U")):
            rows.append(dict(vrp=vr, cand=cn, basis=b, **eval_u(chz if csp else ch, sp, al, u, csp)))
res = pl.DataFrame(rows)
res.write_csv(HERE / "u2_tqqq.csv")
if __name__ == "__main__":
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(3)
    print(res.select("vrp", "cand", "basis", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_P0", "cagr_DEV", "cagr_REP", "dd_DEV", "dd_REP", "n_P0", "n_DEV", "n_REP").sort("vrp", "cand", "basis"))
    print(res.select("vrp", "cand", "basis", "zones").filter(pl.col("basis") == "U"))
