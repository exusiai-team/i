"""E16：VS15b——把 iwm_fri2_d25_w2 换成低 Δ 宽格 iwm_fri2_d10_w4，比例放大 k 倍（issue #41 记录 19–20 第八轮）。

E14：VS15 盈亏 75%–90% 来自 iwm_fri2_d25_w2；E15 / monitor：Δ0.10 宽 4% 风险调整后更好（逐笔 SR 约 2 倍、最坏浅得多），
但每 1 美元风险的收益只有约 1/4。这里只换这一条流，其余（比例、V 系定仓、尾部上限、额度顺序、门槛、其余流的 VIX 停损）全不变：
  base     VS15 现行（exits.hook：多天流 VIX 停损，spy_fri2 收盘停损）
  ctl_old  同 base，但 iwm_fri2_d25_w2 恢复原表出场（收盘 2 倍停损）——换格变体用的是原表出场，对照要同口径
  b_k      iwm_fri2_d10_w4 替换，比例 = min(1, 0.39 × k)，k ∈ K；成交用 s12_resel 原表（13:30、收盘 2 倍停损，2 天流只在周一收盘查）
各段从本金重新起步（同 s26 / e5）；同跌 3% / 12% 用 IS 内在场仓位（e1_account.tail_is）。OOS 已看过，结论以 FWD 为准。
输出 out/e16_vs15b[_1m].csv。
用法（intraday 目录）：THETADATA_TIER=value [E16_CAP=1000000] python -B e16_vs15b.py
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import polars as pl  # noqa: E402

import exits  # noqa: E402
import s12_resel as S12  # noqa: E402

LS, U, W, OUT = A.LS, A.U, A.W, A.OUT
CAP = float(os.environ.get("E16_CAP", 25_000))
A.CAP = CAP
TIER = "VS15"
CUR, NEW = "iwm_fri2_d25_w2", "iwm_fri2_d10_w4"
K = (1.0, 1.5, 2.0, 2.5, 3.0)
SEGS = (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FWD", W.SEGMENTS["FWD"]), ("FULL", (W.S0, W.DATA_END)))


def _streams():
    S = U.TR._lib().S
    if NEW not in S.STREAMS:
        S.STREAMS[NEW] = S.Stream(NEW, "IWM", 4, 2, 0.10, 0.04, None, 2.0)
    return S


def _restore_cur():
    """iwm_fri2_d25_w2 的 13:30 成交表恢复原表（exits.apply 换进去的是 VIX 停损版）。"""
    tb = S12.table()
    for slip in (0.5, 1.0):
        k = ((4, 2, 0.25, 0.02), slip)
        tb[k] = exits._state["orig"][("IWM", k)]
    S12._union.cache_clear()


def variant(var, hooked):
    spec = hooked(TIER)                 # 先按 VS15 换表（VIX 停损）
    w = dict(spec[0])
    if var != "base":
        _restore_cur()
    if var.startswith("b_"):
        rf = w.pop(CUR)
        w[NEW] = round(min(1.0, rf * float(var[2:])), 4)

    def cur_spec(t, _w=w, _s=spec):
        return dict(_w), *_s[1:]
    LS["cur_spec"] = cur_spec
    try:
        row = dict(var=var, cap=CAP, rf_fri2=w.get(NEW, w.get(CUR)))
        for seg, win in SEGS:
            (eq, done, _), _ = A.run(TIER, None, win)
            c, dd = A.stats(eq)
            row |= {f"{seg}_cagr": c, f"{seg}_dd": dd, f"{seg}_calmar": c / -dd if dd < 0 else None}
            if seg == "FULL":
                row["fri2_n"] = sum(1 for x, _u in done if x.info["stream"].startswith("iwm_fri2"))
        row["tail3"], row["tail12"] = A.tail_is(TIER, None)
        row["score"] = row["IS_cagr"] / -row["tail12"]
        return row
    finally:
        LS["cur_spec"] = hooked


if __name__ == "__main__":
    _streams()
    exits.hook(LS)
    hooked = LS["cur_spec"]
    rows = []
    for var in ("base", "ctl_old", *[f"b_{k:g}" for k in K]):
        r = variant(var, hooked)
        rows.append(r)
        print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / f"e16_vs15b{'_1m' if CAP >= 1e6 else ''}.csv")
    pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.with_columns(pl.col(pl.Float64).round(4)))
