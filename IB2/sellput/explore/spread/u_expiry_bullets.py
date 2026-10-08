"""二.2 正文的几条事实（短腿价外、盈亏平衡、每轮收益、轮数、持有天数、在场风险峰值），old 与 U 对照。
用法：PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u_expiry_bullets.py"""
from u_expiry import *

if __name__ == "__main__":
    out = []
    for bundle, keys in (("local", ("REP", "DEV", "FULL")), ("nb", ("REP", "DEV"))):
        d_, c_, f_ = BUNDLES[bundle]
        for u in (False, True):
            res = summarize(F, False, u, bundle)
            for k in keys:
                a, eq, m = res[k]["acct"], res[k]["eq"], res[k]["m"]
                rs = SP.round_stats(a, c_, F)
                pr = per_round(a, eq)
                yrs = len(eq) / 252
                out.append(dict(bundle=bundle, basis="U" if u else "old", per=k, n=rs.height, otm=float(rs["otm"].mean()),
                                be_otm=float(rs["be_otm"].mean()), otm_min=float(rs["otm"].min()), otm_max=float(rs["otm"].max()),
                                round_ret_mean=float(pr.mean()), rounds_per_year=rs.height / yrs, hold=m["avg_hold"],
                                peak_risk=float((eq["at_risk"] / eq["equity"]).max()), fees=m["fees"], total_return=m["total_return"],
                                tp_rate=float((rs["exit"] == "tp").mean()), loss_rate=float((rs["pnl_acct"] < 0).mean())))
    df = pl.DataFrame(out)
    pl.Config.set_tbl_rows(50); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300)
    df.write_csv(HERE / "u_expiry_bullets.csv")
    print(df)
