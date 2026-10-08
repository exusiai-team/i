"""口径 U 对"老K CSP 验证 / 远价外窄 spread / QQQ·SOXX / 参考价口径"（二.1，sell-put-safety-margin-research）的影响检查。

问题：U 的到期规则（两腿都价内 $0 佣金；夹在两行权价之间或离短腿 < 0.25% 时买回短腿 mid + slip × 半价差 + 1 张佣金；两腿都价外作废；CSP 被行权是现金担保 $0）
  会不会改 bt_SOXL / bt_QQQ / bt_SOXX 的逐笔数字？
方法：bt_<T> 的整个网格（价外幅度 × 宽度 × 离到期 3/4/5 天 × 成交口径 market/mid × IV 过滤）用 options.backtest 原样跑一遍（离线，真实盘口，近 1 年窗口），
  对到期退出的 spread 笔按 apply_u 的区间规则重算：zone A/C 不变（options.py 本来到期不收佣金），zone B 用到期日短腿真实盘口买回
  （market 口径按对手价 = slip 1，mid 口径 slip 0；另给 slip 0.5 敏感度）+ 1 张佣金（佣金参数 fee 取 0 与 0.65 两种）。CSP 笔不变（现金担保）。
  不联网、不合成。margin.py（日 K 安全边际、参考价口径）只用标的价格，不涉及期权到期处理，不重跑。
输出：u2_oldk_zones.csv（逐配置 zone 计数）、u2_oldk_delta.csv（受影响配置的 old / U 指标）、u2_oldk_focus.csv（notebook 焦点配置 old / U 对账）
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_oldk.py > u2_oldk.log 2>&1
"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # sellput/：margin、options
from datetime import date
import numpy as np, polars as pl
import margin as M, options as O

HERE = Path(__file__).resolve().parent
START, END, LOOKBACK = date(2025, 9, 25), date(2026, 9, 24), date(2025, 8, 1)
BAND = 0.0025
TICK = {"SOXL": dict(ms=(0.10, 0.15, 0.20, 0.25, 0.30), widths=(None, 1, 2, 5, 0.05), iv_min=1.0, focus_m=0.25, ladder=(None, 2, 5), spread_w=2),
        "SOXX": dict(ms=(0.03, 0.05, 0.07, 0.10, 0.15), widths=(None, 5, 10, 0.02, 0.05), iv_min=0.0, focus_m=0.05, ladder=(None, 5, 10), spread_w=10),
        "QQQ": dict(ms=(0.02, 0.03, 0.04, 0.05, 0.07), widths=(None, 1, 2, 5, 0.01), iv_min=0.0, focus_m=0.03, ladder=(None, 2, 5), spread_w=2)}
HS = (3, 4, 5)


def valid(q):
    return q is not None and np.isfinite(q[0]) and np.isfinite(q[1]) and q[1] > 0 and q[0] >= 0 and q[1] >= q[0]


def apply_u_opt(tr, close, chains, slip, fee, fee_unit):
    """options.backtest 逐笔表的 U 版：只改 spread 的到期退出。返回 (新表, zone 列表)。fee_unit = 回测用的单腿佣金（0 或 0.65），zone B 加 1 张。"""
    cost, fees, zone = [], [], []
    for r in tr.iter_rows(named=True):
        kind, c0, f0 = r["exit"], r["exit_cost"], r["fees"]
        if kind not in ("expiry_itm", "expiry_otm"):
            cost.append(c0); fees.append(f0); zone.append(None)
            continue
        if r["K_long"] is None:
            cost.append(c0); fees.append(f0); zone.append("csp_itm" if kind == "expiry_itm" else "csp_otm")
            continue
        SE, Ks, Kl = close[r["exit_date"]], r["K_short"], r["K_long"]
        w = Ks - Kl
        if SE <= Kl:
            cost.append(c0); fees.append(f0); zone.append("A_both_itm")
        elif SE >= Ks * (1 + BAND):
            cost.append(c0); fees.append(f0); zone.append("C_both_otm")
        else:
            q = O._quote(chains.get((r["E"], r["E"])), Ks)
            if valid(q):
                m, half = (q[0] + q[1]) / 2, (q[1] - q[0]) / 2
                cost.append(float(min(max(m + slip * half, 0.0), w)))
            else:
                cost.append(c0)
            fees.append(f0 + fee_unit); zone.append("B_buyback_short")
    tr = tr.with_columns(pl.Series("exit_cost", cost, dtype=pl.Float64), pl.Series("fees", fees, dtype=pl.Float64), pl.Series("zone", zone, dtype=pl.String))
    tr = tr.with_columns(((pl.col("credit") - pl.col("exit_cost")) * 100 - pl.col("fees")).alias("pnl"))
    return tr.with_columns((pl.col("pnl") / pl.col("capital")).alias("ret"), (pl.col("fees") / (pl.col("credit") * 100)).alias("fee_share"))


zrows, drows, frows = [], [], []
for T, p in TICK.items():
    for END_T in (END, date(2026, 8, 31)):       # SOXX 的本地缓存只到 2026-08（没有 2026-09 的月文件），缺覆盖时退到 08-31
        try:
            daily = M.load_daily(T, LOOKBACK, END_T, download=False)
            puts = O.load_put_eod(T, START.replace(day=1), END_T, download=False)
            break
        except FileNotFoundError as e:
            print(f"[{T}] END {END_T} 缓存未覆盖：{e}", flush=True)
    print(f"[{T}] 实际窗口 {START} → {END_T}", flush=True)
    chains = O._chains(puts)
    close = dict(zip(daily["date"].to_list(), daily["close"].to_numpy()))
    print(f"[{T}] puts {puts.height} 行 {puts['date'].n_unique()} 天；日线 {daily.height} 天", flush=True)
    for fill in ("market", "mid"):
        for iv_min in ((0.0, p["iv_min"]) if p["iv_min"] else (0.0,)):
            for m in p["ms"]:
                for w in p["widths"]:
                    for h in HS:
                        for fee in (0.0, 0.65):
                            tr = O.backtest(daily, puts, m, w, h, start=START, tp=0.8, fill=fill, iv_min=iv_min, fee=fee, _chains_cache=chains)
                            f = O.filled(tr)
                            key = dict(ticker=T, fill=fill, iv_min=iv_min, m=m, width="CSP" if w is None else str(w), h=h, fee=fee)
                            ex = f.filter(pl.col("exit").is_in(["expiry_itm", "expiry_otm"]))
                            s0 = O.summarize(tr)
                            if w is None:
                                zrows.append(dict(**key, n=f.height, n_expiry=ex.height, n_A=0, n_B=0, n_C=0, n_csp_itm=int((ex["exit"] == "expiry_itm").sum())))
                                continue
                            slips = (1.0, 0.5) if fill == "market" else (0.0, 0.5)
                            tu = {}
                            for sl in slips:
                                tu[sl] = apply_u_opt(f, close, chains, sl, 0.65, fee)
                            zc = {z: int(n) for z, n in tu[slips[0]].filter(pl.col("zone").is_not_null()).group_by("zone").len().iter_rows()}
                            zrows.append(dict(**key, n=f.height, n_expiry=ex.height, n_A=zc.get("A_both_itm", 0), n_B=zc.get("B_buyback_short", 0),
                                              n_C=zc.get("C_both_otm", 0), n_csp_itm=0))
                            for sl, tx in tu.items():
                                s1 = O.summarize(tx.drop("zone"))
                                row = dict(**key, slip_u=sl, n=f.height, n_B=zc.get("B_buyback_short", 0),
                                           mean_old=s0.get("mean_ret"), mean_u=s1.get("mean_ret"), worst_old=s0.get("worst"), worst_u=s1.get("worst"),
                                           ann_old=s0.get("ann_ret"), ann_u=s1.get("ann_ret"), win_old=s0.get("win_rate"), win_u=s1.get("win_rate"),
                                           fee_share_old=s0.get("fee_share"), fee_share_u=s1.get("fee_share"),
                                           pnl_old=float(f["pnl"].sum()), pnl_u=float(tx["pnl"].sum()))
                                if zc.get("B_buyback_short", 0) > 0:
                                    drows.append(row)
                                if abs(m - p["focus_m"]) < 1e-9 and h == 5 and fill == "market" and iv_min == p["iv_min"]:
                                    frows.append(row)
zd, dd, fd = pl.DataFrame(zrows, infer_schema_length=None), pl.DataFrame(drows, infer_schema_length=None), pl.DataFrame(frows, infer_schema_length=None)
zd.write_csv(HERE / "u2_oldk_zones.csv"); dd.write_csv(HERE / "u2_oldk_delta.csv"); fd.write_csv(HERE / "u2_oldk_focus.csv")
pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(4)
print("== 配置数 / 含 zone B 的配置数（spread 行，fee=0 一份即可）")
sp0 = zd.filter((pl.col("width") != "CSP") & (pl.col("fee") == 0.0))
print(sp0.group_by("ticker").agg(pl.len().alias("n_cfg"), (pl.col("n_B") > 0).sum().alias("cfg_with_B"), pl.col("n").sum().alias("trades"),
                                 pl.col("n_expiry").sum().alias("expiry_trades"), pl.col("n_A").sum(), pl.col("n_B").sum(), pl.col("n_C").sum()))
print("== CSP 行：价内到期（现金担保交割，U 不改）")
print(zd.filter((pl.col("width") == "CSP") & (pl.col("fee") == 0.0)).group_by("ticker").agg(pl.col("n").sum(), pl.col("n_expiry").sum(), pl.col("n_csp_itm").sum()))
if dd.height:
    dd = dd.with_columns((pl.col("ann_u") - pl.col("ann_old")).alias("d_ann"), (pl.col("mean_u") - pl.col("mean_old")).alias("d_mean"))
    print("== 受影响配置的影响汇总（fee=0）：d_mean = 逐笔平均收益变化，d_ann = 资金-时间年化变化")
    print(dd.filter(pl.col("fee") == 0.0).group_by("ticker", "fill", "slip_u").agg(
        pl.len().alias("cfgs"), pl.col("n_B").sum(), pl.col("d_mean").median().alias("med_d_mean"), pl.col("d_mean").min().alias("min_d_mean"), pl.col("d_mean").max().alias("max_d_mean"),
        pl.col("d_ann").median().alias("med_d_ann"), pl.col("d_ann").min().alias("min_d_ann"), pl.col("d_ann").max().alias("max_d_ann"),
        (pl.col("d_mean") < 0).mean().alias("frac_worse")).sort("ticker", "fill", "slip_u"))

# 焦点：notebook 第 5 节的错开开仓（h = 3,4,5 合在一起）、焦点价外幅度、各宽度，old / U 对账（market 口径，slip_u = 1.0；iv_min 取 notebook 规则）
print("== 焦点错开开仓（h=3,4,5 合并，market，fee 0 / 0.65）old vs U（slip_u 1.0 / 0.5）")
lad = []
for T, p in TICK.items():
    for END_T in (END, date(2026, 8, 31)):
        try:
            daily = M.load_daily(T, LOOKBACK, END_T, download=False); puts = O.load_put_eod(T, START.replace(day=1), END_T, download=False); break
        except FileNotFoundError:
            pass
    chains = O._chains(puts); close = dict(zip(daily["date"].to_list(), daily["close"].to_numpy()))
    for w in p["widths"]:
        for fee in (0.0, 0.65):
            tr = pl.concat([O.backtest(daily, puts, p["focus_m"], w, h, start=START, tp=0.8, iv_min=p["iv_min"], fee=fee, _chains_cache=chains) for h in HS])
            f = O.filled(tr)
            s0 = O.summarize(tr)
            base = dict(ticker=T, m=p["focus_m"], width="CSP" if w is None else str(w), fee=fee, attempts=tr.height, n=f.height, fill_rate=s0.get("fill_rate"), win_old=s0.get("win_rate"),
                        mean_old=s0.get("mean_ret"), worst_old=s0.get("worst"), ann_old=s0.get("ann_ret"), fee_share_old=s0.get("fee_share"))
            if w is None or f.is_empty():
                lad.append(dict(**base, slip_u=None, n_B=0, mean_u=s0.get("mean_ret"), worst_u=s0.get("worst"), ann_u=s0.get("ann_ret"), win_u=s0.get("win_rate"), fee_share_u=s0.get("fee_share")))
                continue
            for sl in (1.0, 0.5):
                tx = apply_u_opt(f, close, chains, sl, 0.65, fee)
                s1 = O.summarize(tx.drop("zone"))
                lad.append(dict(**base, slip_u=sl, n_B=int((tx["zone"] == "B_buyback_short").sum()), mean_u=s1.get("mean_ret"), worst_u=s1.get("worst"), ann_u=s1.get("ann_ret"),
                                win_u=s1.get("win_rate"), fee_share_u=s1.get("fee_share")))
ld = pl.DataFrame(lad, infer_schema_length=None)
ld.write_csv(HERE / "u2_oldk_ladder.csv")
print(ld.select("ticker", "m", "width", "fee", "slip_u", "attempts", "n", "fill_rate", "n_B", "win_old", "win_u", "mean_old", "mean_u", "worst_old", "worst_u", "ann_old", "ann_u", "fee_share_old", "fee_share_u"))
