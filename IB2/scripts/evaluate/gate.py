"""判定（AGENTS.md 五）：唯一的硬规矩 + 亮点逐条点名。
  硬规矩  全段 $25k：年化更高，且（回撤不更深 或 Calmar 更高）；
          把新方案相对对照领先最多、落后最多的各 10 天都换回对照当天的收益后，上一条仍成立（judge）。
  亮点    OOS 也更好、$1M 也成立、同跌 12% / 3% 不更深、不靠单笔（去掉最好一笔 / 一周仍更好）、
          逐年多数不差、统计上站得住（配对置信度、DSR）、向前滚动（策略有 select 时）。
evaluate() 跑齐新方案与对照的各段、各本金，返回 Verdict；数字都来自同一个 Market。"""
from __future__ import annotations

from dataclasses import dataclass, field

from scripts import spec
from scripts.engine.backtest import backtest
from scripts.evaluate import robust, stats, stress, trials
from scripts.evaluate.metrics import summary


def hard_rule(new: dict, base: dict) -> tuple[bool, str]:
    up = new["cagr"] > base["cagr"]
    dd_ok = new["maxdd"] >= base["maxdd"] - 1e-12
    cal_ok = (new["calmar"] or 0) > (base["calmar"] or 0)
    ok = up and (dd_ok or cal_ok)
    why = (f"年化 {new['cagr']:.1%} vs {base['cagr']:.1%}，回撤 {new['maxdd']:.1%} vs {base['maxdd']:.1%}，"
           f"Calmar {new['calmar'] or 0:.2f} vs {base['calmar'] or 0:.2f}")
    return ok, why


def judge(new_full, base_full, k: int = robust.SWAP_DAYS) -> tuple[bool, str]:
    """硬规矩：全段 hard_rule 成立，且领先最多、落后最多的各 k 天都换回对照后 hard_rule 仍成立。"""
    sb = summary(base_full)
    ok, why = hard_rule(summary(new_full), sb)
    swapped, days = robust.swap_top_days(new_full, base_full, k)
    s_ok, s_why = hard_rule(summary(swapped), sb)
    shown = "、".join(str(d) for d in days[:5]) + ("…" if len(days) > 5 else "")
    return ok and s_ok, f"{why}；两边各换回 {len(days)} 天（{shown}）后 {'仍成立' if s_ok else '不成立'}：{s_why}"


@dataclass
class Verdict:
    name: str
    base: str
    progress: bool
    reason: str
    highlights: list = field(default_factory=list)     # (名字, 是否满足, 说明)
    numbers: dict = field(default_factory=dict)

    def markdown(self) -> str:
        head = f"**{self.name} 对 {self.base}：{'算进步' if self.progress else '不算进步'}**（{self.reason}）"
        rows = [f"- {'✅' if ok else '❌' if ok is False else '—'} {n}：{d}" for n, ok, d in self.highlights]
        return "\n".join([head, "", *rows])


def run_set(strategy, market) -> dict:
    """一个策略的全部运行：FULL / IS / OOS 各 $25k，FULL $1M。IS 与 FULL 同起点同本金，直接从 FULL 截出来（Result.until），少跑一遍。"""
    out = {w: backtest(strategy, market, spec.CAPITAL, w) for w in ("FULL", "OOS")}
    (s_full, _), (s_is, e_is) = spec.WINDOWS["FULL"], spec.WINDOWS["IS"]
    out["IS"] = out["FULL"].until(e_is) if s_is == s_full else backtest(strategy, market, spec.CAPITAL, "IS")
    out["FULL_1M"] = backtest(strategy, market, spec.CAPITAL_BIG, "FULL")
    return out


def evaluate(new_strategy, base_strategy, market, n_trials: int | None = None) -> Verdict:
    a, b = run_set(new_strategy, market), run_set(base_strategy, market)
    sa = {k: summary(v) for k, v in a.items()}
    sb = {k: summary(v) for k, v in b.items()}
    ok, why = judge(a["FULL"], b["FULL"])
    hl = []
    o_ok = sa["OOS"]["cagr"] > sb["OOS"]["cagr"] or sa["OOS"]["maxdd"] > sb["OOS"]["maxdd"]
    hl.append(("OOS 也更好", o_ok, f"{sa['OOS']['cagr']:.1%} / {sa['OOS']['maxdd']:.1%} vs {sb['OOS']['cagr']:.1%} / {sb['OOS']['maxdd']:.1%}"))
    m_ok, m_why = hard_rule(sa["FULL_1M"], sb["FULL_1M"])
    hl.append(("$1M 也成立", m_ok, m_why))
    ta = stress.same_drop(a["IS"], market.close, window=spec.WINDOWS["IS"])
    tb = stress.same_drop(b["IS"], market.close, window=spec.WINDOWS["IS"])
    for x in (0.12, 0.03):
        hl.append((f"同跌 {x:.0%} 不更深（IS）", ta[x] >= tb[x] - 1e-9, f"{ta[x]:.0%} vs {tb[x]:.0%}"))
    for nm, fn in (("去掉最好一笔仍更好", robust.without_best_trade), ("去掉最好一周仍更好", robust.without_best_week)):
        r_ok, r_why = hard_rule(summary(fn(a["FULL"])), sb["FULL"])
        hl.append((nm, r_ok, r_why))
    y = robust.yearly_vs(a["FULL"], b["FULL"])
    hl.append(("逐年多数不差", y["not_worse"] * 2 > y["years"], f"{y['not_worse']} / {y['years']} 年不差"))
    n = n_trials if n_trials is not None else trials.count()
    p = stats.pair(a["IS"], b["IS"], n)
    hl.append(("统计上站得住（IS 配对）", None if p["p_boot"] is None else (p["p_boot"] >= 0.95 and (p["dsr"] or 0) >= 0.95),
               f"配对置信度 {p['p_boot']}, DSR {p['dsr']}（N = {n}）"))
    wf = robust.walk_forward(new_strategy, market)
    hl.append(("向前滚动也成立", None if wf is None else None, "策略没有 select，不适用" if wf is None else str(wf)))
    c = robust.concentration(a["FULL"])
    hl.append(("不靠单条流", None if c["top_share"] is None else c["top_share"] < 0.5,
               f"最大一条流 {c['top']} 占已了结盈利 {c['top_share']:.0%}" if c["top_share"] is not None else "无成交"))
    return Verdict(new_strategy.name, base_strategy.name, ok, why, hl,
                   dict(new=sa, base=sb, tail_new=ta, tail_base=tb, pair=p, runs_new=a, runs_base=b))
