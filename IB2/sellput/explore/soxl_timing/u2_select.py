"""口径 U 下重做 SOXL 核心仓 C + 周五快轮 W1 的全部选择与被否决方向的账户级复核（旧口径同跑一遍做对照）。

问题：README 二.4 的每个旋钮（核心 VRP 0.10、W1 VRP 0.10、W1 Δ 0.30 / 0.10 容差 0.08、W1 止盈 50%、W1 单笔 10 / 15 / 20%、
合计上限 50% / 70%、核心 8%、仓位前沿）和试错表里的否决项（止损与 Δ / VRP 平仓、第二道门槛、W2、深短腿）都是旧口径（到期一律按收盘内在价值）下定的。U 下还成立吗？
方法：u2_patch.use(u) 切换 apply_u（账户层）；run_multi 小数张数（笔记 s10 的选参口径）+ 整数张数 $25k（README 报数口径）都跑；
  每个旋钮一个 sec，列：cagr / dd / sharpe（全段）、较差段 Sharpe sh_min、P0 / DEV / REP 年化、最差月、在场风险峰值。
  选择规则沿用笔记：核心 VRP 与 W1 VRP 看较差段 Sharpe 与 CAGR（笔记以 80.4% / 1.45 对 97.0% / 1.60 把核心门槛从 0.15 降到 0.10；W1 门槛取 Sharpe 与较差段 Sharpe 最高）；
  W1 Δ 看三段 mean ror 全正 + 平台中间 + 账户回撤；止盈看每持有日 ror；仓位看 Sharpe 平台与回撤、较差段 Sharpe。
输出：u2_select.csv（全部行）、u2_select.txt（分节表）。离线、确定性，只读本地缓存。
用法（在 soxl_timing 下）：PYTHONUTF8=1 ../../../.venv/Scripts/python.exe -B u2_select.py > u2_select.log 2>&1
"""
import u2_patch as P
from s10_frontier import *
import s05_account as S5

HERE = Path(__file__).resolve().parent
KEEP = ["cagr_FULL", "dd_FULL", "sh_FULL", "n_FULL", "sh_min", "cagr_P0", "cagr_DEV", "cagr_REP", "worst_m", "peak_risk", "hold"]


def ex_vrp(ctx):
    v = ctx["vrp"]
    return "vrp_neg" if v is not None and v == v and v < 0 else None


def ex_delta(ctx):
    d = S5.delta_at(ctx["d"], ctx["E"], ctx["Ks"])
    return "delta" if d == d and d >= 0.5 else None


def with_(leg, **kw):
    """替换腿里的 SP 字段（止盈 / 止损 / Δ 容差 ...）。"""
    n, sp, a, p, e, r = leg
    return (n, replace(sp, **kw), a, p, e, r)


def with_exit(leg, fn):
    n, sp, a, p, e, r = leg
    return (n, sp, a, p, fn, r)


def perday(leg):
    """这条腿在全段候选逐笔表上的笔数、mean ror、每持有日 ror（不经账户，U 下已含到期买回）。"""
    n, sp, a, p, e, r = leg
    tr, _ = S5.make_trades2(sp, *FULL, allow=a, pick=p, exit_fn=e)
    f = SP.filled(tr)
    return dict(t_n=f.height, t_mean=float(f["ror"].mean()), t_perday=float(f["ror"].sum() / f["hold"].clip(1).sum()))


rows = []


def go(sec, name, legs, cap, frac, u, extra=None):
    res = run_multi(legs, cap, frac=frac)
    rows.append(dict(sec=sec, name=name, basis="U" if u else "old", frac=frac, **{k: res.get(k) for k in KEEP}, **(extra or {})))


def C(vrp=0.10, risk=0.08, **kw):
    return leg_core(vrp, risk, **kw)


def W1(risk=0.15, vrp=0.10, **kw):
    return leg_fri_g(vrp, risk, **kw)


def W2(risk=0.15, vrp=0.10):
    return leg_fri(2, vrp=vrp, risk=risk)


if __name__ == "__main__":
    for u in (False, True):
        P.use(u)
        tag = "U" if u else "old"
        print("basis", tag, flush=True)

        # a) 核心 VRP 门槛（C 单独；C + W1 整数 8% + 15% 上限 70%；C + W1 小数 8% + 20% 上限 70%）
        for v in (None, 0.0, 0.05, 0.075, 0.10, 0.125, 0.15, 0.20):
            go("a_core_vrp", f"C vrp{v} 单独 r8", [C(v)], 0.4, True, u)
            go("a_core_vrp", f"C vrp{v} 单独 r8", [C(v)], 0.4, False, u)
            go("a_core_vrp", f"C vrp{v} r8 + W1 r15 cap70", [C(v), W1(0.15)], 0.7, False, u)
            go("a_core_vrp", f"C vrp{v} r8 + W1 r20 cap70", [C(v), W1(0.20)], 0.7, True, u)

        # b) W1 VRP 门槛（单独 r20 cap60 小数 = 笔记 s10 §1；与 C0.10 合做整数 15%）
        for v in (None, 0.0, 0.05, 0.075, 0.10, 0.125, 0.15):
            go("b_w1_vrp", f"W1 vrp{v} 单独 r20", [W1(0.20, v)], 0.6, True, u, perday(W1(0.20, v)))
            go("b_w1_vrp", f"C0.10 r8 + W1 vrp{v} r15 cap70", [C(), W1(0.15, v)], 0.7, False, u)
            go("b_w1_vrp", f"C0.10 r8 + W1 vrp{v} r20 cap70", [C(), W1(0.20, v)], 0.7, True, u)

        # c) W1 结构：短腿 Δ × 长腿 Δ（容差 0.08），再单看容差
        for sd in (0.20, 0.25, 0.30, 0.35, 0.40, 0.50):
            for ld in (0.05, 0.10, 0.15):
                go("c_w1_delta", f"W1 sd{sd}/ld{ld} 单独 r20", [W1(0.20, sd=sd, ld=ld)], 0.6, True, u, perday(W1(0.20, sd=sd, ld=ld)))
                go("c_w1_delta", f"C0.10 r8 + W1 sd{sd}/ld{ld} r15 cap70", [C(), W1(0.15, sd=sd, ld=ld)], 0.7, False, u)
                go("c_w1_delta", f"C0.10 r8 + W1 sd{sd}/ld{ld} r20 cap70", [C(), W1(0.20, sd=sd, ld=ld)], 0.7, True, u)
        for tol in (0.02, 0.04, 0.06, 0.08, 0.10, 0.12):
            go("c_w1_tol", f"W1 0.30/0.10 tol{tol} 单独 r20", [with_(W1(0.20), delta_tol=tol)], 0.6, True, u, perday(with_(W1(0.20), delta_tol=tol)))
            go("c_w1_tol", f"C0.10 r8 + W1 tol{tol} r15 cap70", [C(), with_(W1(0.15), delta_tol=tol)], 0.7, False, u)

        # d) 止盈：W1 与核心
        for tp in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, None):
            go("d_w1_tp", f"W1 tp{tp} 单独 r20", [W1(0.20, tp=tp)], 0.6, True, u, perday(W1(0.20, tp=tp)))
            go("d_w1_tp", f"C0.10 r8 + W1 tp{tp} r15 cap70", [C(), W1(0.15, tp=tp)], 0.7, False, u)
            go("d_w1_tp", f"C0.10 r8 + W1 tp{tp} r20 cap70", [C(), W1(0.20, tp=tp)], 0.7, True, u)
        for tp in (0.5, 0.6, 0.7, 0.8, 0.9, None):
            go("d_core_tp", f"C0.10 tp{tp} 单独 r8", [C(tp=tp)], 0.4, True, u, perday(C(tp=tp)))
            go("d_core_tp", f"C0.10 tp{tp} r8 + W1 r15 cap70", [C(tp=tp), W1(0.15)], 0.7, False, u)
            go("d_core_tp", f"C0.10 tp{tp} r8 + W1 r20 cap70", [C(tp=tp), W1(0.20)], 0.7, True, u)

        # e) 仓位前沿：核心单笔 × W1 单笔 × 合计上限（整数 $25k 与小数各一份）
        for rc in (0.04, 0.06, 0.08, 0.10, 0.12):
            for rw in (0.10, 0.15, 0.20, 0.25):
                for cap in (0.5, 0.7, 1.0):
                    for fr in (False, True):
                        go("e_frontier", f"C r{rc} + W1 r{rw} cap{cap}", [C(0.10, rc), W1(rw)], cap, fr, u)
        for rw in (0.10, 0.15, 0.20, 0.25, 0.30):
            go("e_frontier", f"W1 单独 r{rw} cap100", [W1(rw)], 1.0, False, u)

        # f) 被否决的方向，账户级
        base = lambda rw: [C(), W1(rw)]
        for fr, rw in ((False, 0.15), (True, 0.20)):
            go("f_base", f"C + W1 r{rw}（基准）", base(rw), 0.7, fr, u)
            # f1 止损
            for sl in (1.0, 2.0):
                go("f_stoploss", f"W1 止损 {sl}× 权利金 r{rw}", [C(), with_(W1(rw), sl=sl)], 0.7, fr, u)
                go("f_stoploss", f"C 止损 {sl}× 权利金 + W1 r{rw}", [with_(C(), sl=sl), W1(rw)], 0.7, fr, u)
                go("f_stoploss", f"C 与 W1 都止损 {sl}×", [with_(C(), sl=sl), with_(W1(rw), sl=sl)], 0.7, fr, u)
            # f2 Δ / VRP 转负平仓
            for nm, fn in (("vrp<0", ex_vrp), ("Δ≥0.5", ex_delta)):
                go("f_exitrule", f"W1 {nm} 就平 r{rw}", [C(), with_exit(W1(rw), fn)], 0.7, fr, u)
                go("f_exitrule", f"C {nm} 就平 + W1 r{rw}", [with_exit(C(), fn), W1(rw)], 0.7, fr, u)
                go("f_exitrule", f"C 与 W1 都 {nm} 就平", [with_exit(C(), fn), with_exit(W1(rw), fn)], 0.7, fr, u)
            # f3 第二道门槛 / 下跌日倾斜
            c10 = allow_set(0.10)
            pk = c10 & dates(pl.col("vrp_pk") >= 0.3)
            down_tilt = pl.when(pl.col("t").is_in(list(DOWN))).then(0.12).otherwise(0.06)
            go("f_gate2", f"C pk≥0.3 + W1 r{rw}", [("C", F, pk, None, None, 0.08), W1(rw)], 0.7, fr, u)
            go("f_gate2", f"C 下跌日 r12 / 其他 r6 + W1 r{rw}", [("C", F, c10, None, None, down_tilt), W1(rw)], 0.7, fr, u)
            go("f_gate2", f"C 只开下跌日 r8 + W1 r{rw}", [("C", F, c10 & DOWN, None, None, 0.08), W1(rw)], 0.7, fr, u)
            go("f_gate2", "C pk≥0.3 r8 单独", [("C", F, pk, None, None, 0.08)], 0.4, fr, u)
            go("f_gate2", "C 下跌日 r12 / 其他 r6 单独", [("C", F, c10, None, None, down_tilt)], 0.4, fr, u)
            go("f_gate2", "C 只开下跌日 r8 单独", [("C", F, c10 & DOWN, None, None, 0.08)], 0.4, fr, u)
            # f4 W2
            go("f_w2", f"C + W1 r{rw} + W2 r{rw}", [C(), W1(rw), W2(rw)], 0.7, fr, u)
            go("f_w2", f"C + W2 r{rw}", [C(), W2(rw)], 0.7, fr, u)
            go("f_w2", f"W1 r{rw} + W2 r{rw}", [W1(rw), W2(rw)], 0.7, fr, u)
            go("f_w2", f"W2 r{rw} 单独", [W2(rw)], 0.7, fr, u)
            # f5 深短腿（组合层面，0.40 / 0.50Δ，长腿 0.10 / 0.15）
            for sd, ld in ((0.40, 0.10), (0.40, 0.15), (0.50, 0.10), (0.50, 0.15)):
                go("f_deep", f"C + W1 sd{sd}/ld{ld} r{rw}", [C(), W1(rw, sd=sd, ld=ld)], 0.7, fr, u)
                go("f_deep", f"W1 sd{sd}/ld{ld} 单独 r20", [W1(0.20, sd=sd, ld=ld)], 0.6, True, u)

    P.use(False)
    df = pl.DataFrame(rows, infer_schema_length=None)
    df.write_csv(HERE / "u2_select.csv")
    pl.Config.set_tbl_rows(1000); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(260)
    with open(HERE / "u2_select.txt", "w", encoding="utf-8") as fh:
        for sec in df["sec"].unique(maintain_order=True):
            for fr in (False, True):
                x = df.filter((pl.col("sec") == sec) & (pl.col("frac") == fr))
                if x.is_empty():
                    continue
                fh.write(f"\n=== {sec}  ({'小数张' if fr else '整数张 $25k'})\n")
                piv = x.drop("sec", "frac").with_columns(pl.col(c).round(3) for c in x.columns if x[c].dtype == pl.Float64 and c not in ("sec", "frac"))
                fh.write(str(piv.sort("name", "basis")) + "\n")
    print("done", df.height)
