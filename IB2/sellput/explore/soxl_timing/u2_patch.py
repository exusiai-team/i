"""口径 U 补丁库（供 u2_* 脚本导入，自己不跑实验）。

问题：SOXL C + W1 的选择与否决都是旧口径（到期一律按收盘内在价值结算）下做的，U 下是否还成立。
做法（不改库，不改 s01–s11）：
  1) S5.make_trades2 换成"原函数 + spread/u_expiry.apply_u"（账户层，同 spread/u_combo.py），并按 (U 开关, sp, 区间, allow, pick, exit_fn) 记忆，
     网格里只改仓位 / 上限时不重复造逐笔表；
  2) s02_exits.points（s01 面板上的"任意日平仓点"）换成 points_u：只改最后一个到期点，同样三区规则
     （两腿价内 → 最大亏损、$0 平仓费；价内 0.25% 以内或两腿之间 → 买回短腿 mid + slip×半价差、1 张佣金；两腿价外 → $0）；
  3) run_script(name)：用 runpy 原样跑 s0x 脚本的 __main__，stdout 写 u2_<name>.txt，write_parquet 改写成 u2_ 前缀（不覆盖旧文件）。
用法：见 u2_wrap.py / u2_select.py。
"""
import sys, runpy, contextlib
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE.parent / "spread"))
import s05_account as S5
import s02_exits as S2
from s05_account import pl, np, SP


def _load_apply_u():
    """从 spread/u_expiry.py 抽出 BAND / _valid / apply_u 的源码原样执行。
    直接 import u_expiry 会在模块级再载入一份 local + nb 两套数据（load_nb 内存吃紧，上次就是这样 MemoryError），而这里只要纯函数。"""
    import ast
    src = (HERE.parent / "spread" / "u_expiry.py").read_text(encoding="utf-8")
    keep = [n for n in ast.parse(src).body
            if (isinstance(n, ast.FunctionDef) and n.name in ("_valid", "apply_u"))
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "BAND" for t in n.targets))]
    ns = dict(pl=pl, np=np, SP=SP)
    exec(compile(ast.Module(body=keep, type_ignores=[]), "u_expiry(apply_u)", "exec"), ns)
    return ns["apply_u"], ns["BAND"]


apply_u, BAND = _load_apply_u()

_orig_make = S5.make_trades2
_orig_points = S2.points
STATE = dict(u=False)
_memo = {}


def _akey(allow):
    return None if allow is None else hash(frozenset(allow))


def _pkey(pick):
    return None if pick is None else tuple(c.cell_contents for c in (pick.__closure__ or ()))


def make_trades2_memo(sp, start, end, allow=None, pick=None, exit_fn=None):
    k = (STATE["u"], repr(sp), start, end, _akey(allow), _pkey(pick), exit_fn)
    if k not in _memo:
        tr, paths = _orig_make(sp, start, end, allow=allow, pick=pick, exit_fn=exit_fn)
        if STATE["u"] and not tr.is_empty():
            tr = apply_u(tr, S5.daily, S5.ch, sp.slip, sp.fee, csp=False)
        _memo[k] = (tr, paths)
    return _memo[k]


def points_u(s, slip=0.5):
    """s02.points 的 U 版：到期点的 X / fees / M / ror 按三区规则重算；提前平仓点不动。"""
    p = _orig_points(s, slip)
    fee = S2.FEE
    cache, rows = {}, []
    for r in s.select("sid", "E", "exp_date", "Ks", "Kl", "S_E", "settle", "W").unique("sid").iter_rows(named=True):
        SE, Ks, Kl, W = r["S_E"], r["Ks"], r["Kl"], r["W"]
        if SE <= Kl:
            x, f = r["settle"], 2 * fee
        elif SE >= Ks * (1 + BAND):
            x, f = r["settle"], 2 * fee
        else:
            x, f = r["settle"], 3 * fee            # 回退：无报价 / 到期日不在日线 → 内在价值 + 1 张佣金（同 apply_u）
            if r["exp_date"] == r["E"]:
                k = (r["E"], Ks)
                if k not in cache:
                    cache[k] = S5.ch.quote(r["E"], r["E"], Ks)
                q = cache[k]
                if q is not None and np.isfinite(q[0]) and np.isfinite(q[1]) and q[1] > 0 and q[0] >= 0 and q[1] >= q[0]:
                    x = float(min(max((q[0] + q[1]) / 2 + slip * (q[1] - q[0]) / 2, 0.0), W))
        rows.append((r["sid"], x, f))
    fx = pl.DataFrame(rows, schema=["sid", "Xu", "fu"], orient="row")
    p = p.join(fx, on="sid", how="left").with_columns(
        pl.when(pl.col("expiry")).then(pl.col("Xu")).otherwise(pl.col("X")).alias("X"),
        pl.when(pl.col("expiry")).then(pl.col("Xu")).otherwise(pl.col("M")).alias("M"),
        pl.when(pl.col("expiry")).then(pl.col("fu")).otherwise(pl.col("fees")).alias("fees")).drop("Xu", "fu")
    return p.with_columns(((pl.col("C") - pl.col("X") - pl.col("fees")) / pl.col("ML")).alias("ror"))


def use(u):
    """u=True：口径 U；False：旧口径（复现 README 原数字，用作对照）。账户层与面板层同时切换。"""
    STATE["u"] = bool(u)
    S5.make_trades2 = make_trades2_memo
    S2.points = points_u if u else _orig_points


def run_script(name, u=True):
    """原样跑 soxl_timing/<name>.py 的 __main__（含 s0x 星号导入，拿到的是补丁后的 points / make_trades2）。"""
    use(u)
    pre = "u2_" if u else "u2old_"
    _wp = pl.DataFrame.write_parquet

    def wp(self, file, *a, **k):
        f = Path(file)
        return _wp(self, f.with_name(pre + f.name) if f.parent.resolve() == HERE else f, *a, **k)

    pl.DataFrame.write_parquet = wp
    out = HERE / f"{pre}{name}.txt"
    script = next(HERE.glob(f"{name}_*.py"))      # s10 → s10_frontier.py
    try:
        with open(out, "w", encoding="utf-8") as fh, contextlib.redirect_stdout(fh):
            runpy.run_path(str(script), run_name="__main__")
    finally:
        pl.DataFrame.write_parquet = _wp
    return out
