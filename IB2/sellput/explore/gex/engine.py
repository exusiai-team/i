"""#121 第4轮 H6：把 gamma wall / GEX 的启发做成 IWMWG60 的变体，经现行 IB2/scripts 引擎完整回测（口径 L；只研究，不进 strategy/、不登记）。

引擎还读不了持仓量，研究阶段照专题二 policy.py 的办法接：GEX 状态表盘前按 futu.py 算好（d 当天 06:30 的 OI × 前一日 IV，到期 ≤ 120 天；
13:30 价格在 Gamma Flip 哪侧用 13:30 那根 1 分钟 K 线的收盘），策略子类在周五流开仓时查表。若采用再把 OI 接进 view。
变体（看结果前写定，只动周五流，周一流不动）：
  GXN   周五 13:30 在 flip 左侧（负 gamma）→ 尾部预算 × 0.7
  GXP   在 flip 右侧（正 gamma）→ 尾部预算 × 1.4
  PWB   短腿躲到 put wall 下面：put wall ≤ Δ0.25 短腿且 ≥ 短腿 − 1.5% × F 时，短腿改成低于 put wall 的最高行权价（bid > 0），长腿照旧 ≤ 短腿 − 2% × F
  PWBP  PWB 只在正 gamma 时做（课程：墙只在正 gamma 区是支撑）
对照（GXP 过了硬规矩后补，判断是信息还是杠杆）：
  UNI   全部周五尾部预算 × (1 + 0.4 × 正 gamma 占比)，平均加仓同 GXP
  RND<k> 按 (种子 k, 日期) 确定性随机挑同样比例的周五 × 1.4
  PD<名> / RD<k>  H8：原始持仓特征（raw.py pch_flag() 的 PCH）标记的周五 × 0.7 / 随机挑 1/3 的周五 × 0.7
  PX<名> 不用期权数据的代理（proxy.py：MOM / HI / LV / ABV）挑同比例的周五 × 1.4
基档 IWMWG60（正式对照）；BASE=FB 改套 IWMWG60FB。MKT=1 开仓改市价单（去掉限价成交运气）。GEXTAB=45 改用 flip45.py 的 ≤ 45 天 flip（定义扰动）。
选腿缓存（weekday.pick）的键不含变体，所以每个变体单独一个进程跑。
在 IB2/ 下运行：uv run python -B sellput/explore/gex/engine.py <变体>   输出 out/eq_[f45]<g60|fb>[_mkt]_<变体>.parquet；报表见 engine_report.py"""
import os
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import polars as pl

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))

from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.engine.backtest import backtest  # noqa: E402
from scripts.plugin import weekday  # noqa: E402
from scripts.plugin.weekday import executable_net, legs_of, pick_strikes  # noqa: E402
from strategy.iwmw import IWMW  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
MKT = os.environ.get("MKT") == "1"
BASE = "IWMWG60FB" if os.environ.get("BASE") == "FB" else "IWMWG60"
FRI = {"iwm_fri2_d25_w2", "iwm_fri1_d25_w2"}
G = {r["d"]: r for r in pl.read_parquet(OUT / ("futu_fri45.parquet" if os.environ.get("GEXTAB") == "45" else "futu_fri.parquet")).iter_rows(named=True)}
PX = {r["d"]: r for r in pl.read_parquet(OUT / "proxy_fri.parquet").join(pl.read_parquet(OUT / "pch_fri.parquet"), on="d", how="left").iter_rows(named=True)}
P_POS = float(np.mean([r["P810"] for r in G.values() if r.get("P810") is not None]))     # 正 gamma 周五占比（UNI / RND 对照用）


class Gex(IWMW):
    MODE = "BASE0"

    def _open(self, bt, s, at, sym=None, weight=None):
        t = bt.now.date()
        r = G.get(t) if s.name in FRI else None
        self._gx = r
        if r is None or self._caps is None or not self.MODE.startswith(("GX", "UNI", "RND", "PX", "PD", "RD")) or r.get("P810") is None:
            return super()._open(bt, s, at, sym, weight)
        if self.MODE == "UNI":                 # 对照：全部周五统一加仓，平均倍数同 GXP
            m = 1 + 0.4 * P_POS
        elif self.MODE.startswith("PX"):       # 朴素代理（proxy.py）：同比例的周五 × 1.4
            m = 1.4 if PX.get(t, {}).get(self.MODE[2:]) else 1.0
        elif self.MODE.startswith("PD"):       # H8：原始持仓特征标记的周五 × 0.7（raw.py pch_flag()）
            m = 0.7 if PX.get(t, {}).get(self.MODE[2:]) else 1.0
        elif self.MODE.startswith("RD"):       # 安慰剂：随机挑 1/3 的周五 × 0.7
            m = 0.7 if np.random.default_rng([int(self.MODE[2:]), t.toordinal()]).random() < 1 / 3 else 1.0
        elif self.MODE.startswith("RND"):      # 安慰剂：按日期 + 种子的确定性随机，挑同样比例的周 × 1.4
            m = 1.4 if np.random.default_rng([int(self.MODE[3:]), t.toordinal()]).random() < P_POS else 1.0
        else:
            m = 0.7 if (self.MODE == "GXN" and not r["P810"]) else 1.4 if (self.MODE == "GXP" and r["P810"]) else 1.0
        saved = self._caps
        self._caps = tuple(c * m for c in saved)
        try:
            return super()._open(bt, s, at, sym, weight)
        finally:
            self._caps = saved

    def _pick(self, v, sym, E, delta, width, at, gday):
        r = getattr(self, "_gx", None)
        if self.MODE not in ("PWB", "PWBP") or r is None or r.get("pw") is None or (self.MODE == "PWBP" and not r.get("P810")):
            return super()._pick(v, sym, E, delta, width, at, gday)
        g = v.cached(("weekday.greeks", sym, E, gday), lambda: self._greeks(v, sym, E, at, gday))
        if g is None or isinstance(g, str):
            return g
        ks = pick_strikes(g, delta, width)
        if ks is None:
            return None
        K, b, a, _, F = g
        Ks, pw = ks[0], r["pw"]
        if Ks - 0.015 * F <= pw <= Ks:
            c = K[(K < pw) & (b > 0)]
            if len(c):
                Ks = float(c.max())
                lower = K[K <= Ks - width * F + 1e-9]
                if not len(lower):
                    return None
                ks = (Ks, float(lower.max()))
        j = [np.flatnonzero(K == k)[-1] for k in ks]
        legs = legs_of(sym, E, *ks)
        net = float(executable_net(legs, b[j], a[j]))
        if not np.isfinite(net) or net >= 0:
            return None
        return legs, net


def main():
    mode = sys.argv[1]
    tier = IWMW.VARIANTS[BASE]
    if MKT:
        tier = replace(tier, entry=None)
    st = type(mode, (Gex,), {"MODE": mode, "VARIANTS": {mode: tier}})(mode)
    market = load_market([st])
    res = backtest(st, market, spec.CAPITAL, (spec.S0, spec.DATA_END))
    tag = ("f45" if os.environ.get("GEXTAB") == "45" else "") + f"{'fb' if BASE != 'IWMWG60' else 'g60'}{'_mkt' if MKT else ''}_{mode}"
    res.equity.write_parquet(OUT / f"eq_{tag}.parquet")
    res.trades.write_parquet(OUT / f"tr_{tag}.parquet")
    print(tag, res.trades.height, "笔", float(res.equity["equity"][-1]))


if __name__ == "__main__":
    main()
