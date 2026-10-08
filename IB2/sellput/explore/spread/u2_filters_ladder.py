"""口径 U 重跑"入场过滤叠加"与"到期阶梯"：FINAL 的 VRP 信号上再加趋势 / IV / 急跌 / 冷却门，MA200 代替 VRP，以及同时开两条到期阶梯。

问题：笔记否掉了（a）在 VRP 之上叠加趋势 / IV rank / 单日跌幅 / 50 日线 / 离 20 日高点 / 波动加速 / 亏损冷却 15 天，（b）用 MA200 代替 VRP，
  （c）同时开两条到期（7+14、10+21 天）。这些在 U 下结论变不变？
方法：原探索脚本没有留下（笔记原话），这里按笔记描述和 synth/e25_guards.py 的门定义重构，只用真实 SOXL 日线（yfinance 复权收盘，本地缓存，不联网）和真实期权链，
  不碰任何合成 / 代理 IV。FINAL 引擎（SP.make_trades + apply_u + SP.simulate，$25k 整数张，8% / 40%），三段 + 全段，old / U 各跑。
  门：ma20 / ma50 = 收盘 > 均线（用 spread.features 的 ma20 / ma50 = 收盘 / 均线 − 1，> 0；初版误用 > 1 导致 0 笔，已修）；dd20 = 收盘 / 20 日最高 > 0.85；rvacc = rv5 < 1.2 rv20；drop1 = 前一日跌幅不超过 5%；
  ivrank = iv_atm 在过去 120 个交易日（至少 60）里的分位 >= 0.5；cool15 = 任一笔亏损平仓后 15 个交易日不开（按平仓日之后屏蔽，无前视）。
  阶梯：两条到期各自选腿、共用同一个 8% / 40%（或各半 4% / 20%）预算，按开仓日先后抢额度。
  ※ 这些是按笔记描述重构的，不保证与当年的实现逐值相同；FINAL（无门）一行是官方引擎，可对账。
输出：u2_filters.csv（门 / MA200 / 阶梯，old 与 U）。
用法（在 IB2/sellput/explore/spread 下）：
  PYTHONUTF8=1 ../../../../.venv/Scripts/python.exe -B u2_filters_ladder.py > u2_filters_ladder.log 2>&1
"""
from u2_common import *

daily, q, feats, ch = load_local("SOXL")
ALL = {**PERIODS3, "FULL": FULL}
D14, D21 = (11, 14, 18), (18, 21, 25)

# ---- 真实日线特征（yfinance 复权收盘，本地缓存）
yf = pl.read_parquet(HERE.parents[2] / "data" / "yf" / "adj_SOXL.parquet").select("date", "close").sort("date")
lr = pl.col("close").log().diff()
yf = yf.with_columns((pl.col("close") / pl.col("close").rolling_mean(20)).alias("ma20"), (pl.col("close") / pl.col("close").rolling_mean(50)).alias("ma50"),
                     (pl.col("close") / pl.col("close").rolling_mean(200)).alias("ma200"), (pl.col("close") / pl.col("close").rolling_max(20)).alias("dd20"),
                     (lr.rolling_std(5) / lr.rolling_std(20)).alias("acc"), pl.col("close").pct_change().alias("ret1"))
iv = feats.select("date", "iv_atm").sort("date").drop_nulls()
v = iv["iv_atm"].to_numpy()
rank = [float((v[max(0, i - 119):i + 1] <= v[i]).mean()) if i >= 59 else np.nan for i in range(len(v))]      # 过去 120 个观测（含当天）里 iv_atm 的分位
iv = iv.with_columns(pl.Series("ivrank", rank))
F_ = feats.join(yf.drop("close"), on="date", how="left").join(iv.select("date", "ivrank"), on="date", how="left")
vrp_ok = allow_by(F_, pl.col("vrp") >= SP.FINAL_VRP)
sel = lambda e: set(F_.filter(e)["date"].to_list())
GATE = {"无门（FINAL）": None, "ma20": sel(pl.col("ma20") > 0), "ma50": sel(pl.col("ma50") > 0), "dd20>0.85": sel(pl.col("dd20") > 0.85),
        "rvacc<1.2": sel(pl.col("acc") < 1.2), "前一日跌<=5%": sel(pl.col("ret1") > -0.05), "ivrank>=0.5": sel(pl.col("ivrank") >= 0.5)}
days_all = daily["date"].to_list()
ix = {d: i for i, d in enumerate(days_all)}


def build(chain, sp, allow, per, u):
    tr, paths = SP.make_trades(chain, daily, sp, per[0], per[1], allow=allow)
    if u:
        tr = apply_u(tr, daily, ch, sp.slip, sp.fee)
    return tr, paths


def account_int(streams, sp, per):
    """streams = [(tr, paths), ...] → SP.simulate（整数张）。各流的成交行与路径按下标对齐后拼接。"""
    trs, allp = [], []
    for tr, paths in streams:
        f = SP.filled(tr)
        if f.is_empty():
            continue
        trs.append(f); allp += paths
    if not trs:
        return None, None, None
    tr = pl.concat(trs, how="diagonal_relaxed")
    # 同一天多笔时按流的先后抢额度：concat 顺序即抢额度顺序（simulate 按 filled 行序遍历 by_entry）
    eq, acct = SP.simulate(tr, allp, daily, sp, per[0], per[1])
    return eq, acct, SP.metrics(eq, acct)


def metrics_row(name, group, basis, res):
    r = dict(group=group, name=name, basis=basis)
    shs = []
    for k, (eq, acct, m) in res.items():
        if m is None:
            r |= {f"cagr_{k}": 0.0, f"dd_{k}": 0.0, f"sh_{k}": float("nan"), f"n_{k}": 0}
            if k != "FULL":
                shs.append(float("nan"))
            continue
        r |= {f"cagr_{k}": m["cagr"], f"dd_{k}": m["max_dd"], f"sh_{k}": m["sharpe"], f"n_{k}": m["trades"]}
        if k == "FULL":
            r |= {"worst_month": m["worst_month"], "peak_risk": float((eq["at_risk"] / eq["equity"]).max())}
        else:
            shs.append(m["sharpe"])
    r["sh_min"] = float(np.nanmin(shs)) if not all(np.isnan(shs)) else float("nan")
    return r


def run_single(sp, allow_fn, u):
    """allow_fn(per) → 该段放行集合；单流。"""
    return {k: account_int([build(ch, sp, allow_fn(per), per, u)], sp, per) for k, per in ALL.items()}


def cooled(sp, base_allow, per, u, n=15):
    """先按 base_allow 建一遍，亏损平仓日之后 n 个交易日从放行集合里剔除（无前视：只用已平仓的结果）。
    亏损笔平仓后屏蔽会影响后续开仓，进而改变后续亏损笔，这里一次迭代到不动点（最多 5 轮）。"""
    al = set(base_allow)
    for _ in range(5):
        tr, _ = build(ch, sp, al, per, u)
        f = SP.filled(tr)
        block = set()
        for d in f.filter(pl.col("pnl") < 0)["exit_date"].to_list():
            i = ix.get(d)
            if i is not None:
                block |= set(days_all[i + 1:i + 1 + n])
        new = set(base_allow) - block
        if new == al:
            break
        al = new
    return al


rows = []
F = SP.FINAL
for u, b in ((False, "old"), (True, "U")):
    for gn, g in GATE.items():
        al = vrp_ok if g is None else vrp_ok & g
        rows.append(metrics_row(gn, "gate", b, run_single(F, lambda per, al=al: al, u)))
    rows.append(metrics_row("cool15", "gate", b, run_single(F, lambda per, u=u: cooled(F, vrp_ok, per, u), u)))
    # MA200 代替 VRP；以及无信号
    rows.append(metrics_row("MA200 代替 VRP", "signal", b, run_single(F, lambda per: sel(pl.col("ma200") > 1), u)))
    rows.append(metrics_row("无信号（每天可开）", "signal", b, run_single(F, lambda per: None, u)))
    # 阶梯：同一信号（VRP >= 0.15）下两条到期同时开
    for nm, d1, d2, sp_ in (("21d 单条（FINAL）", D21, None, F), ("14d 单条", D14, None, F),
                            ("7d+14d 共用 8%/40%", (5, 7, 9), D14, F), ("10d+21d 共用 8%/40%", (8, 10, 14), D21, F), ("14d+21d 共用 8%/40%", D14, D21, F),
                            ("7d+14d 各半 4%/20%", (5, 7, 9), D14, replace(F, risk=0.04, max_risk=0.20)),
                            ("10d+21d 各半 4%/20%", (8, 10, 14), D21, replace(F, risk=0.04, max_risk=0.20)),
                            ("14d+21d 各半 4%/20%", D14, D21, replace(F, risk=0.04, max_risk=0.20))):
        res = {}
        for k, per in ALL.items():
            sts = [build(ch, replace(sp_, dte=d), vrp_ok, per, u) for d in (d1, d2) if d is not None]
            res[k] = account_int(sts, sp_, per)
        rows.append(metrics_row(nm, "ladder", b, res))

df = pl.DataFrame(rows, infer_schema_length=None)
df.write_csv(HERE / "u2_filters.csv")

if __name__ == "__main__":
    pl.Config.set_tbl_rows(300); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(300); pl.Config.set_float_precision(3)
    print(df.select("group", "name", "basis", "sh_P0", "sh_DEV", "sh_REP", "sh_min", "cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "cagr_P0", "cagr_DEV", "cagr_REP",
                    "dd_DEV", "dd_REP", "worst_month", "peak_risk").sort("group", "name", "basis"))
