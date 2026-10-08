"""SOXL put spread 全面板（只用真实期权 EOD）：每个收盘 × 1–38 天内每个到期日 × 短腿 Δ × 长腿 Δ，
记录开仓报价与到期前逐日盯市路径，供"任意一天开、任意一天提前平"的组合检验。

输出（同一组 (t, E, 短腿, 长腿) 只存一份）：
  s01_spread.parquet  每笔一行：开仓两腿买卖价、Δ、IV、成交量、该到期日的 ATM IV、到期结算
  s01_target.parquet  (sid, sd, ld)：哪个 Δ 目标选到了这笔
  s01_path.parquet    每笔每个持有日一行（t 之后、到期日之前）：两腿中间价差 M、两腿半价差之和 H、短腿 Δ / IV、长腿 IV、标的收盘
wk = 到期日所在周 − 开仓日所在周（0 = 本周）。
"""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from datetime import timedelta
from _base import *
HERE = Path(__file__).resolve().parent   # 本组的中间结果与输出放在本目录

SD = (0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.50)
LD = (0.02, 0.05, 0.08, 0.10, 0.15, 0.20, 0.25)
MAX_DTE = 38

daily, q, feats, ch = load_local("SOXL")
d = daily.sort("date")
dates, close = d["date"].to_list(), d["close"].to_numpy()
monday = lambda x: x - timedelta(days=x.weekday())

spreads, targets, sids = [], [], {}
for i, t in enumerate(dates):
    S = close[i]
    for dte, E in sorted(ch.exps.get(t, [])):
        if dte < 1 or dte > MAX_DTE or E > dates[-1]:
            continue
        c = ch.by[(t, E)]
        K, bid, ask, dl, iv = c["strike"], c["bid"], c["ask"], -c["delta"], c["iv"]
        atm = int(np.argmin(np.abs(K / S - 1) + np.where(np.isfinite(iv), 0, 9)))
        okS = (K < S) & (bid > 0) & np.isfinite(dl)
        for sd in SD:
            dev = np.abs(dl - sd)
            ok = okS & (dev <= max(0.02, 0.35 * sd))
            if not ok.any():
                continue
            a = np.flatnonzero(ok)[np.argmin(dev[ok])]
            okL = (K < K[a]) & (ask > 0) & np.isfinite(dl)
            if not okL.any():
                continue
            for ld in LD:
                if ld > 0.75 * sd:
                    continue
                b = np.flatnonzero(okL)[np.argmin(np.abs(dl - ld)[okL])]
                key = (t, E, K[a], K[b])
                if key not in sids:
                    sids[key] = len(sids)
                    j = i + 1
                    while j < len(dates) and dates[j] < E:
                        j += 1
                    je = j if j < len(dates) and dates[j] == E else j - 1     # 到期日不在日线里：按到期前最后一个收盘结算
                    SE = float(close[je])
                    spreads.append(dict(
                        sid=sids[key], t=t, E=E, dte=dte, wk=(monday(E) - monday(t)).days // 7, wd=t.weekday(), S=float(S),
                        Ks=float(K[a]), Kl=float(K[b]), bid_s=float(bid[a]), ask_s=float(ask[a]), bid_l=float(bid[b]), ask_l=float(ask[b]),
                        d_s=float(dl[a]), d_l=float(dl[b]), iv_s=float(iv[a]), iv_l=float(iv[b]), iv_E=float(iv[atm]),
                        vol_s=int(c["volume"][a]), vol_l=int(c["volume"][b]), rs_s=float(c["rel_spread"][a]), rs_l=float(c["rel_spread"][b]),
                        exp_date=dates[je], S_E=SE, hold_td=je - i, settle=float(max(K[a] - SE, 0) - max(K[b] - SE, 0))))
                targets.append((sids[key], sd, ld))

sp = pl.DataFrame(spreads).with_columns(
    (pl.col("Ks") - pl.col("Kl")).alias("W"),
    ((pl.col("bid_s") + pl.col("ask_s") - pl.col("bid_l") - pl.col("ask_l")) / 2).alias("M0"),
    (((pl.col("ask_s") - pl.col("bid_s")) + (pl.col("ask_l") - pl.col("bid_l"))) / 2).alias("H0"),
    (1 - pl.col("Ks") / pl.col("S")).alias("otm_s"), (1 - pl.col("Kl") / pl.col("S")).alias("otm_l"))
tg = pl.DataFrame(targets, schema=["sid", "sd", "ld"], orient="row")

# 路径：每笔展开到 (t, 到期) 之间的每个交易日，按 (date, E, strike) 连两腿报价；缺报价沿用上一个
td = pl.DataFrame({"date": dates, "ix": np.arange(len(dates))})
ix = dict(zip(dates, range(len(dates))))
legs = q.select("date", pl.col("expiration").alias("E"), pl.col("strike"), "bid", "ask", "delta", "iv")
pa = (sp.select("sid", "t", "E", "Ks", "Kl", pl.col("t").replace_strict(ix, return_dtype=pl.Int64).alias("i0"),
                pl.col("hold_td").cast(pl.Int64))
      .with_columns(pl.int_ranges(1, pl.col("hold_td")).alias("j")).explode("j").drop_nulls("j")
      .with_columns((pl.col("i0") + pl.col("j")).alias("ix")).join(td, on="ix")
      .join(legs.rename({"strike": "Ks", "bid": "bs", "ask": "as_", "delta": "ds", "iv": "vs"}), on=["date", "E", "Ks"], how="left")
      .join(legs.rename({"strike": "Kl", "bid": "bl", "ask": "al", "delta": "dl", "iv": "vl"}), on=["date", "E", "Kl"], how="left")
      .sort("sid", "j")
      .with_columns(pl.col("bs").is_null().or_(pl.col("bl").is_null()).alias("miss"),
                    ((pl.col("bs") + pl.col("as_") - pl.col("bl") - pl.col("al")) / 2).alias("M"),
                    (((pl.col("as_") - pl.col("bs")) + (pl.col("al") - pl.col("bl"))) / 2).alias("H"),
                    (-pl.col("ds")).alias("dS"), pl.col("vs").alias("ivS"), pl.col("vl").alias("ivL"))
      .with_columns(pl.col(c).forward_fill().over("sid") for c in ("M", "H", "dS", "ivS", "ivL"))
      .join(d.select("date", pl.col("close").alias("S")), on="date")
      .select("sid", "j", "date", "S", "M", "H", "dS", "ivS", "ivL", "miss"))
# 开仓后第一天就缺报价（前面没有可沿用的）：用开仓报价补
pa = pa.join(sp.select("sid", "M0", "H0", "d_s", "iv_s", "iv_l"), on="sid").with_columns(
    pl.col("M").fill_null(pl.col("M0")), pl.col("H").fill_null(pl.col("H0")), pl.col("dS").fill_null(pl.col("d_s")),
    pl.col("ivS").fill_null(pl.col("iv_s")), pl.col("ivL").fill_null(pl.col("iv_l"))).drop("M0", "H0", "d_s", "iv_s", "iv_l")

if __name__ == "__main__":
    for name, df in (("spread", sp), ("target", tg), ("path", pa)):
        df.write_parquet(HERE / f"s01_{name}.parquet")
    print("spreads", sp.height, "targets", tg.height, "path rows", pa.height, "missing marks", int(pa["miss"].sum()))
    print(sp.group_by("wk").agg(pl.len(), pl.col("dte").min().alias("dte_min"), pl.col("dte").max().alias("dte_max")).sort("wk"))
