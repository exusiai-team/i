"""S8 PR #15 改进轮的候选档在盘中执行下的检验：稳健 = wide+eff+stop2+grade，进取 / 放大 = stop2（`ab_xasset/u_long_refine.py`）。

候选的定义靠 u_long_select 的模块级开关（U_VARIANT 环境变量：扩网格登记新流、stop2 把 EOD 流换成加收盘 2 倍停损的版本、
grade 分级尾部上限），所以每个变体单独跑一次进程：
  U_VARIANT=wide+eff+stop2+grade THETADATA_TIER=value python -B s8_cands.py 稳健
  U_VARIANT=stop2 THETADATA_TIER=value python -B s8_cands.py 进取 放大
  U_VARIANT=wide+eff+stop2+grade S8_SRC=lev THETADATA_TIER=value python -B s8_cands.py 进取 放大   （进取 / 放大 = 稳健候选 × 1.5 / 2）
IWM 流换成訊號面板（isig.py）的盘中成交，同样加收盘 2 倍停损（rules.cs_2.0，持有 ≥ 2 天才有）；SPY 流、RUTW 补位单仍是 EOD（已带停损）。
执行：eod（不换，应重现 PR #15 的数字）、fix_1550、fix_1330（门槛 union）。输出 out/s8_<变体或 SRC>.csv。
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import sys

ROLES = [a for a in sys.argv[1:]]
sys.argv = sys.argv[:1] + ["r3"]          # u_long_select 按第 3 轮的设置导入（U_VARIANT 只配 r3）

import polars as pl  # noqa: E402

import isim as I  # noqa: E402
import s6_midday as S6  # noqa: E402
import s7_tiers as T  # noqa: E402

VARIANT = os.environ.get("U_VARIANT", "")
SRC = os.environ.get("S8_SRC", VARIANT)    # 候选比例从 long/u_long_select_r3_<SRC>.json 读（lev = 稳健候选 × k，仍用 wide+eff+stop2+grade 的开关）
POLS = ("eod", "fix_1550", "fix_1330")


def spec(role):
    p = json.loads((I.C.LONG / f"u_long_select_r3_{SRC}.json").read_text(encoding="utf-8"))["pick"][f"FINAL|{role}"]
    scen, caps = I.LS.tail_of(p["mode"])
    return dict(p["w"]), scen, caps, None


def job(a):
    role, pol, slip, cap, win = a
    assert I.LS.VARIANT == VARIANT and I.LS.STOP == 2.0
    r = T.run(f"cand_{role}", pol, slip, cap, win, spec=spec(role), rule="cs2")
    return dict(r, variant=SRC)


def main():
    assert VARIANT, "要 U_VARIANT"
    jobs = [(r, p, 0.5, 25_000, w) for r in ROLES for p in POLS for w in ("FULL", "IWMI", "SEL", "HOLD", "F1", "F2", "F3")]
    jobs += [(r, p, s, c, w) for r in ROLES for p in POLS for w in ("IWMI", "HOLD") for s, c in ((1.0, 25_000), (0.5, 1_000_000))]
    with mp.get_context("spawn").Pool(4) as pool:
        df = pl.DataFrame(pool.map(job, jobs, chunksize=1))
    df.write_csv(I.OUT / f"s8_{SRC}.csv")
    m = df.filter((pl.col("slip") == 0.5) & (pl.col("capital") == 25_000)).with_columns(
        ((pl.col("cagr") * 100).round(1).cast(str) + "/" + (pl.col("dd") * 100).round(1).cast(str)).alias("v"))
    pl.Config.set_tbl_rows(100); pl.Config.set_tbl_width_chars(200)
    print(m.pivot(on="policy", index=["tier", "window"], values="v").sort("tier", "window"))


if __name__ == "__main__":
    main()
