"""VS15：IWM / SPY 按星期几的 put 价差，波动反向定仓（2026-10-13 前的默认档，RESULT.md 历史档）。VS1 是同一策略、比例与尾部上限按 × 1 档。
机制（开仓时点、门槛、定仓、尾部预算、出场、到期买回）在 scripts/plugin/weekday.py，这里只给参数。

六条流（额度顺序 = 列出顺序）：
  spy_fri5_d20_w8   SPY 周五 → 第 5 个交易日，Δ 0.20，宽 8%，止盈 30%
  iwm_mon1_d25_w8   IWM 周一 → 周二，Δ 0.25，宽 8%
  iwm_mon2_d10_w8   IWM 周一 → 周三，Δ 0.10，宽 8%
  spy_thu6_d40_w16  SPY 周四 → 第 6 个交易日，Δ 0.40，宽 16%，止盈 30%
  iwm_fri2_d25_w2   IWM 周五 → 周二，Δ 0.25，宽 2%
  spy_fri2_d15_w2   SPY 周五 → 周二，Δ 0.15，宽 2%
定仓 × 波动倍数 0.1763 / (IWM、SPY 前一日 20 日已实现波动的平均)，夹在 [0.5, 1.5]；尾部上限 c = 0.35（VS1）/ 0.50（VS15）。"""
from dataclasses import replace

from scripts.plugin.weekday import VOL, Tier, WeekdaySpreads, scale

VS1 = {"spy_fri5_d20_w8": 0.05, "iwm_mon1_d25_w8": 0.22, "iwm_mon2_d10_w8": 0.13, "spy_thu6_d40_w16": 0.21,
       "iwm_fri2_d25_w2": 0.26, "spy_fri2_d15_w2": 0.19}
VARIANTS = {"VS15": Tier(scale(VS1, 1.5), 0.50, VOL), "VS1": Tier(VS1, 0.35, VOL),
            # #41 记录 36：盘中开仓改限价单（限价 = 中间价 + k × 半个对手价差，挂到 IWM 13:59 / SPY 15:59；C = 没成交时市价补单）
            **{f"VS15M{n}{'C' if c else ''}": Tier(scale(VS1, 1.5), 0.50, VOL, entry=(k, c))
               for n, k in (("0", 0.0), ("5", 0.5)) for c in (False, True)},
            "VS1M5": Tier(VS1, 0.35, VOL, entry=(0.5, False))}     # #41 记录 38：限价开仓套到 VS1
VARIANTS |= {"VS15M5P1": replace(VARIANTS["VS15M5"], entry_confirm=(1, 1)),
             "VS15M5H2": replace(VARIANTS["VS15M5"], entry_confirm=(0, 2))}  # #41 记录 72：限价触价的穿价 / 持续确认


def _drop_thu(t: Tier, refill: bool) -> Tier:
    """#41 记录 40：删 spy_thu6_d40_w16；refill = 它的额度按比例分给其余五条流（总额度不变）。"""
    rest = {n: w for n, w in t.weights.items() if n != "spy_thu6_d40_w16"}
    if refill:
        rest = scale(rest, sum(t.weights.values()) / sum(rest.values()))
    return replace(t, weights=rest)


# #41 记录 42：收盘停损 NS = 不设、S3 = 3 倍权利金
VARIANTS |= {f"{b}{n}": replace(VARIANTS[b], stop=x) for b in ("VS15", "VS15M5") for n, x in (("NS", None), ("S3", 3.0))}
VARIANTS |= {f"{b}X{'R' if r else ''}": _drop_thu(VARIANTS[b], r) for b in ("VS15", "VS15M5") for r in (False, True)}
# #41 记录 44：停损 3 倍叠加删周四流、套到 VS1M5
VARIANTS |= {f"{b}S3": replace(VARIANTS[b], stop=3.0) for b in ("VS15M5X", "VS15M5XR", "VS1M5")}
# #41 记录 46：2 倍权利金停损，但用中间价判断
VARIANTS |= {"VS15M5MID": replace(VARIANTS["VS15M5"], stop_mid=True)}
# #41 记录 48：中间价触发 × 3 倍；中间价触发套到 VS1M5 / VS15
VARIANTS |= {"VS15M5MIDS3": replace(VARIANTS["VS15M5"], stop=3.0, stop_mid=True),
             "VS1M5MID": replace(VARIANTS["VS1M5"], stop_mid=True), "VS15MID": replace(VARIANTS["VS15"], stop_mid=True)}


def _fri2_width(t: Tier, w: int) -> Tier:
    """#41 记录 50：iwm_fri2 宽 2% 换成宽 w%，比例与额度顺序不变。"""
    return replace(t, weights={(f"iwm_fri2_d25_w{w}" if n == "iwm_fri2_d25_w2" else n): x for n, x in t.weights.items()})


VARIANTS |= {f"{b}F{w}": _fri2_width(VARIANTS[b], w) for b in ("VS15", "VS15M5") for w in (3, 4)}


def _swap(t: Tier, names: dict) -> Tier:
    """换流（同比例、同位置）：names = 旧流名 → 新流名。"""
    return replace(t, weights={names.get(n, n): x for n, x in t.weights.items()})


# #41 记录 76：周一两条 IWM 流只改宽度（每单位尾部预算收的溢价，宽 2% 是宽 8% 的 2.6–2.8 倍，记录 75）；MW4 = 宽 4% 作邻域，M1W2 只改 iwm_mon1 作拆解
_W2 = {"iwm_mon1_d25_w8": "iwm_mon1_d25_w2", "iwm_mon2_d10_w8": "iwm_mon2_d10_w2"}
VARIANTS |= {"VS15MW2": _swap(VARIANTS["VS15"], _W2), "VS15MIDMW2": _swap(VARIANTS["VS15MID"], _W2),
             "VS15MW4": _swap(VARIANTS["VS15"], {"iwm_mon1_d25_w8": "iwm_mon1_d25_w4", "iwm_mon2_d10_w8": "iwm_mon2_d10_w4"}),
             "VS15M1W2": _swap(VARIANTS["VS15"], {"iwm_mon1_d25_w8": "iwm_mon1_d25_w2"})}


# #41 记录 78：只做 IWM，IWM 该到期星期几挂牌前不开 RUTW 补位（Tier.fill = False）；其余不变
VARIANTS |= {f"{b}I": replace(VARIANTS[b], fill=False) for b in ("VS15", "VS15M5XRS3")}
# #41 记录 78：只做 IWM 后 iwm_mon1 只在 IWM 周二到期挂牌后开，正是记录 75 测单位溢价的区间；只改它的宽度（W4 = 邻域；
# VS15M5XRS3M1W2 = 带 RUTW 补位的同一改动，作拆解）
_M1 = "iwm_mon1_d25_w8"
VARIANTS |= {"VS15M5XRS3IM1W2": _swap(VARIANTS["VS15M5XRS3I"], {_M1: "iwm_mon1_d25_w2"}),
             "VS15M1W2I": _swap(VARIANTS["VS15I"], {_M1: "iwm_mon1_d25_w2"}),
             "VS15M5XRS3IM1W4": _swap(VARIANTS["VS15M5XRS3I"], {_M1: "iwm_mon1_d25_w4"}),
             "VS15M5XRS3M1W2": _swap(VARIANTS["VS15M5XRS3"], {_M1: "iwm_mon1_d25_w2"})}
# #41 记录 80：纯 IWM，再去掉两条 SPY 流（比例不挪给 IWM 流：它们都被尾部预算卡住，挪了也用不上）
VARIANTS |= {"VS15M5XRS3IM1W2O": replace(VARIANTS["VS15M5XRS3IM1W2"], weights={
    n: w for n, w in VARIANTS["VS15M5XRS3IM1W2"].weights.items() if not n.startswith("spy_")})}

# #41 记录 82：IWM 周二到期挂牌前（2024-04 以前），iwm_fri2 改开 IWM 自己的周五 → 周一（同 Δ0.25、宽 2%、比例与额度位置）。
# FB = 主变体；VS15M1W2IFB = 套档
_FB = {"iwm_fri2_d25_w2": "iwm_fri1_d25_w2"}
VARIANTS |= {"VS15M5XRS3IM1W2FB": replace(VARIANTS["VS15M5XRS3IM1W2"], alt=_FB),
             "VS15M1W2IFB": replace(VARIANTS["VS15M1W2I"], alt=_FB)}
# #41 记录 84：重测 VSC（平静时跌幅 ≤ 4.7% 的情景上限 × clip(τ / 20 日波动, 1, 1.25)）在现行最优档与 VS15M1W2I 上
VARIANTS |= {f"{b}C": replace(VARIANTS[b], cap_vol=(0.047, 1.25)) for b in ("VS15M5XRS3IM1W2", "VS15M1W2I")}


class VS15(WeekdaySpreads):
    VARIANTS = VARIANTS


STRATEGY = VS15
