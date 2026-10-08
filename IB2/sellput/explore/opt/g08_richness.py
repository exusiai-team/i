"""G08：权利金厚度门槛——开仓权利金 / 宽度（cr_w，slip 0.5 后）低于 c 时不开。
先看 iwm_mon1、iwm_fri1、iwm_mon2 单独加门槛，再和 ts 门槛（周五 ts < 1）组合。IS 选阈值，REP 样本外。"""
from __future__ import annotations

from final import _sig
from g_lib import fmt, report, tier


def cr_w(p):
    return -(p["m"][0] + 0.5 * p["h"][0]) / ((p["Ks"] - p["Kl"]) * 100)


def rich(c):
    return lambda t0, p: cr_w(p) >= c


def ts_ok(t0, p):
    return _sig()[t0]["ts"] < 1.0


def both(*fs):
    return lambda t0, p: all(f(t0, p) for f in fs)


if __name__ == "__main__":
    print(f"A 原档              {fmt(report(tier('A')[0]))}")
    for n in ("iwm_mon1", "iwm_fri1"):
        for c in (0.008, 0.010, 0.0125, 0.015, 0.0175):
            print(f"A {n} cr_w≥{c:.4f} {fmt(report(tier('A', entry={n: rich(c)})[0]))}")
    for c in (0.02, 0.03, 0.04, 0.05, 0.06):
        print(f"A iwm_mon2 cr_w≥{c:.3f}  {fmt(report(tier('A', entry={'iwm_mon2': rich(c)})[0]))}")
    print()
    for c in (0.010, 0.0125, 0.015):
        ent = {"iwm_fri1": ts_ok, "iwm_mon1": rich(c)}
        print(f"A fri ts<1 + mon cr_w≥{c:.4f} {fmt(report(tier('A', entry=ent)[0]))}")
