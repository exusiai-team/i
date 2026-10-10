"""E5：SPY 周四流换格的账户层（issue #41 探索轮，交接优先级 a / b 的账户部分；逐笔见 e4_thu6.py）。

对含 spy_thu6_d40_w16 的档，只把这一条流换掉，其余（比例、V 系定仓、尾部上限、额度顺序、门槛）全不变：
  base       现行：Δ0.40 / 宽 16% / 收盘止盈 30% + 收盘 2 倍停损
  base_e4    同 base，但 15:50 成交用 e4 路径重算（核对：应与 base 逐位相同，否则 e4 路径与 l_spy1550 不同源）
  w8         宽 8%（同 Δ、同平仓），一张的最大亏损约减半，$25k 下颗粒度细一倍
  nostop     宽 16%，只留收盘止盈 30%，不停损（E4：IS / OOS / 2022H2 逐笔都不比停损差）
  w8_nostop  宽 8% + 不停损
比例照抄原流（比例按每张最大亏损定张数，所以宽 8% 同比例 ≈ 张数翻倍、风险金额相同）；尾部预算照样约束。
15:50 成交：换格后的流用 e4 路径按对应规则重算（slip 0.5 / 1.0 都建），写进 l_spy1550 的成交表；没有分钟数据的日子留 EOD（宽 8% 的 EOD 格
L_st6_d40_w8 已在 wide 网格里），EOD 那几笔仍带收盘 2 倍停损。各段从本金重新起步（同 s26）；同跌 3% / 12% 用 IS 内在场仓位（同 s26.tail_is）。
用法（intraday 目录，先 e4_thu6.py paths）：THETADATA_TIER=value [E5_CAP=1000000] python -B e5_thu6_acct.py → out/e5_acct[_1m].csv
"""
import os

os.environ["U_EXEC"] = "L"
import e1_account as A  # noqa: E402

import pickle  # noqa: E402
from functools import lru_cache  # noqa: E402

import polars as pl  # noqa: E402

import e4_thu6 as E4  # noqa: E402
import isim as I  # noqa: E402
import l_spy1550 as L  # noqa: E402

LS, U, W, OUT = A.LS, A.U, A.W, A.OUT
CAP = float(os.environ.get("E5_CAP", 25_000))
A.CAP = CAP
CUR = "spy_thu6_d40_w16"
VARIANTS = {"base": (0.16, None), "base_e4": (0.16, "cs_2.0"), "w8": (0.08, "cs_2.0"), "nostop": (0.16, "none"), "w8_nostop": (0.08, "none")}


def _streams():
    S = U.TR._lib().S
    for w in (0.08,):
        n = f"spy_thu6_d40_w{int(w * 100)}"
        if n not in S.STREAMS:
            S.STREAMS[n] = S.Stream(n, "SPY", 3, 6, 0.40, w, 0.3, 2.0)
    return S


@lru_cache(maxsize=1)
def _paths():
    return pickle.loads(E4.OUTP.read_bytes())


_ORIG: dict = {}


def install(width, rule):
    """把 (3, 6, 0.40, width) 的 15:50 成交表换成 e4 路径按 rule 重算的版本；rule = None 时恢复原表。"""
    tb = L.table()
    key = (3, 6, 0.40, width)
    for slip in L.SLIPS:
        if (key, slip) not in _ORIG:
            _ORIG[(key, slip)] = tb.get((key, slip))
        if rule is None:
            if _ORIG[(key, slip)] is not None:
                tb[(key, slip)] = _ORIG[(key, slip)]
            continue
        d = _paths()
        rl = E4.rule_of(rule)
        out = {}
        for p in d["paths"]:
            if (round(p["delta"], 2), round(p["width"], 2)) != key[2:]:
                continue
            y = I.to_trade(p, d["fwd"][p["t0"]], slip, rl)
            if y is not None:
                out[p["t0"]] = (y, p["F0"])
        tb[(key, slip)] = out
    L._union.cache_clear()


def run_variant(tier, var):
    width, rule = VARIANTS[var]
    for w in (0.08, 0.16):
        install(w, None)
    if rule is not None:
        install(width, rule)
    name = CUR if width == 0.16 else f"spy_thu6_d40_w{int(width * 100)}"
    spec = LS["cur_spec"](tier)
    w0 = spec[0]
    w = {(name if n == CUR else n): v for n, v in w0.items()}

    def cur_spec(t, _w=w, _s=spec):
        return dict(_w), *_s[1:]
    LS["cur_spec"] = cur_spec
    try:
        row = dict(tier=tier, var=var, cap=CAP)
        for seg, win in (("IS", W.SEGMENTS["IS"]), ("OOS", W.SEGMENTS["OOS"]), ("FULL", (W.S0, W.DATA_END))):
            (eq, done, _), _ = A.run(tier, None, win)
            c, dd = A.stats(eq)
            n_thu = sum(u for x, u in done if x.info["stream"].startswith("spy_thu6"))
            row |= {f"{seg}_cagr": c, f"{seg}_dd": dd, f"{seg}_calmar": c / -dd, f"{seg}_n": len(done), f"{seg}_thu_lots": n_thu}
        row["tail3"], row["tail12"] = A.tail_is(tier, None)
        row["score"] = row["IS_cagr"] / -row["tail12"]
        return row
    finally:
        LS["cur_spec"] = ORIG_SPEC


ORIG_SPEC = LS["cur_spec"]

if __name__ == "__main__":
    S = _streams()
    tiers = [t for t in ("VS1", "VS15", "L1", "V1", "V15", "V2", "L2") if CUR in S.TIERS.get(t, {})]
    rows = []
    for tier in tiers:
        for var in VARIANTS:
            r = run_variant(tier, var)
            rows.append(r)
            print({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)
    df = pl.DataFrame(rows)
    df.write_csv(OUT / f"e5_acct{'_1m' if CAP >= 1e6 else ''}.csv")
    pl.Config.set_tbl_rows(60); pl.Config.set_tbl_cols(-1); pl.Config.set_tbl_width_chars(250)
    print(df.select("tier", "var", *[pl.col(c).round(3) for c in df.columns if c.endswith(("cagr", "dd", "calmar")) or c in ("tail3", "tail12", "score")]))
