"""生成（并可执行）每个标的的 notebook：margin_<T>.ipynb（安全边际）、bt_<T>.ipynb（期权 EOD 回测），
SPREAD 里的标的另有 spread_<T>.ipynb（put credit spread 账户回测）。

换标的 / 换参数：改 TICKERS 里那一行，运行 `python make_notebooks.py [--run] [TICKER ...] [margin|bt|spread ...]`。
notebook 只有参数 cell 因标的而异，逻辑都在 margin.py / options.py / spread.py。
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import nbformat as nbf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))     # IB2：窗口只从 scripts/spec.py 取
from scripts import spec  # noqa: E402
NOTE = "../../.agents/notes/implemented/feature/2026-09-26-sell-put-safety-margin-research.md"
NOTE_SPREAD = "../../.agents/notes/implemented/feature/2026-09-26-soxl-put-credit-spread-account-backtest.md"
NOTE_CSP = "../../.agents/notes/implemented/feature/2026-09-26-put-spread-vs-csp-per-round.md"
SPREAD = {"SOXL"}        # spread.FINAL 只在 SOXL 上选过参

# ms：候选价外幅度；widths：None = CSP，≥1 为美元宽度，<1 为现价比例；iv_min：开仓要求的短腿 IV
TICKERS = {
# ladder：第 5 节细看的宽度；spread_w：对照"单笔 4%"用的那档（SOXX 行权价间距大、盘口宽，窄 spread 基本成交不了）
    "SOXL": dict(ms=(0.10, 0.15, 0.20, 0.25, 0.30), widths=(None, 1, 2, 5, 0.05), iv_min=1.0, focus_m=0.25,
                 ladder=(None, 2, 5), spread_w=2),
    "SOXX": dict(ms=(0.03, 0.05, 0.07, 0.10, 0.15), widths=(None, 5, 10, 0.02, 0.05), iv_min=0.0, focus_m=0.05,
                 ladder=(None, 5, 10), spread_w=10),
    "QQQ": dict(ms=(0.02, 0.03, 0.04, 0.05, 0.07), widths=(None, 1, 2, 5, 0.01), iv_min=0.0, focus_m=0.03,
                ladder=(None, 2, 5), spread_w=2),
}


def lit(d: date) -> str:
    return f"date({d.year}, {d.month}, {d.day})"


# 主窗口 = spec.OOS；LOOKBACK 往前留 55 天给前日涨跌 / rv20 预热；LONG_START 是 margin 复验窗口起点（不是口径窗口）
COMMON = dict(start=lit(spec.OOS[0]), end=lit(spec.OOS[1]), lookback=lit(spec.OOS[0] - timedelta(days=55)),
              long_start=lit(date(2024, 7, 1)))


def md(s):
    return nbf.v4.new_markdown_cell(s.strip())


def code(s):
    return nbf.v4.new_code_cell(s.strip())


SETUP = """
import sys
from datetime import date, timedelta
import polars as pl
from IPython.display import display, Markdown
sys.path.insert(0, ".")
pl.Config.set_tbl_rows(40); pl.Config.set_tbl_cols(30); pl.Config.set_tbl_width_chars(220)
pl.Config.set_float_precision(4)
"""


def margin_nb(t: str, p: dict) -> nbf.NotebookNode:
    return nbf.v4.new_notebook(cells=[
        md(f"""
# {t} sell put 安全边际（日K）

问题：从开仓日到周期权结算，{t} 跌了多少？各分位对应多大的"安全边际"，最坏是哪几天？
口径、取舍与验收标准见 [研究笔记]({NOTE})。本 notebook 由 `make_notebooks.py` 生成，逻辑在 `margin.py`。

- `r_settle = close_E / P_t − 1`：决定是否被行权，**用它选 strike**
- `r_path = min(low_t..low_E) / P_t − 1`：持仓期最深回撤（盯市浮亏、保证金）
- 持有期重叠，行不独立：独立样本数看 **n_weeks（到期周数）**，区间按到期周整块 bootstrap
"""),
        code(f"""
from datetime import date
TICKER = "{t}"
START, END = {COMMON['start']}, {COMMON['end']}   # 主窗口：近 1 年开仓日
LOOKBACK = {COMMON['lookback']}                      # 更早的数据只用来算前日涨跌 / rv20
LONG_START = {COMMON['long_start']}                  # 复验窗口起点
REF = "mid"          # 开仓参考价：mid=(high+low)/2 | high（最保守）| open | close
H_MAX = 10           # 离到期最多几个交易日
QS = (0.005, 0.01, 0.025, 0.05)
MARGINS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.35) if TICKER == "SOXL" else (0.02, 0.03, 0.05, 0.07, 0.10, 0.15)
LINES = MARGINS[3:5]  # 图上画竖线的边际
N_BOOT = 1000
"""),
        code(SETUP + "import margin as M"),
        md("## 1 数据完整性"),
        code("""
daily = M.load_daily(TICKER, LOOKBACK, END)
info = M.integrity(daily)
print({k: v for k, v in info.items() if not isinstance(v, pl.DataFrame)})
print("日期缺口 > 4 自然日："); display(info["gaps_over_4_days"])
print("疑似拆合股（隔夜 > 40%）："); display(info["suspect_splits"])
"""),
        md("## 2 核心表 pairs：一行 = 第 t 天开仓、到期日 E 结算"),
        code("""
pairs = M.build_pairs(daily, start=START, ref=REF, h_max=H_MAX)
print(f"{pairs.height} 行，{pairs['t'].n_unique()} 个开仓日，{pairs['E'].n_unique()} 个到期周")
pairs.head(12)
"""),
        md("## 3 总体分布与安全边际"),
        code("M.fig_hist(pairs, margins=LINES, title=f'{TICKER} r_settle 分布（虚线处标注击穿率）').show()"),
        code("M.fig_ecdf(pairs, margins=LINES, title=f'{TICKER} 左尾累积分布：多少比例的开仓跌得比 x 更深').show()"),
        code("""
print("安全边际 m(q) = -quantile_q(r_settle)，ci = 90% 按到期周 bootstrap")
display(M.margin_table(pairs, QS, n_boot=N_BOOT))
print("同样口径看持仓期最深回撤 r_path：")
display(M.margin_table(pairs, QS, col="r_path", n_boot=N_BOOT))
print("击穿率：rate = 行级比例；hit_weeks = 至少一行击穿的到期周数（独立事件数）")
display(M.breach_table(pairs, MARGINS))
"""),
        md("## 4 最坏的 10 个样本（输出对应交易日）"),
        code("""
print("按 r_settle："); display(M.worst(pairs, 10))
print("按 r_path："); display(M.worst(pairs, 10, col="r_path"))
"""),
        md("## 5 条件分布\n\n灰点 = 该组到期周 < 30，不下结论。"),
        code("M.fig_heat(pairs, title=f'{TICKER} 安全边际 × 离到期交易日数 h').show()"),
        code("""
tab_h = M.margin_table(pairs, (0.01, 0.025, 0.05), by="h", n_boot=N_BOOT)
M.fig_cond(tab_h.with_columns(pl.col("group").cast(pl.String)), 0.025,
           title=f"{TICKER} q=2.5% 安全边际 × h（离交割交易日）").show()
display(tab_h.filter(pl.col("group").cast(pl.Int64).is_between(3, 9)).pivot("q", index="group", values="margin"))
"""),
        code("""
for by, name in (("prev_dir", "前日收跌 / 收涨"), ("prev_bucket", "前日涨跌幅分档"),
                 ("weekday", "开仓星期"), ("rv_bucket", "20 日已实现波动率五分位")):
    tab = M.margin_table(pairs.drop_nulls(by), (0.025, 0.05), by=by, n_boot=N_BOOT)
    M.fig_cond(tab, 0.05, title=f"{TICKER} q=5% 安全边际：{name}").show()
    display(M.breach_table(pairs.drop_nulls(by), LINES, by=by))
"""),
        code("M.fig_timeline(pairs, h=5, margins=LINES, title=f'{TICKER} h=5 的 r_settle 随开仓日：尾部是否扎堆').show()"),
        md("## 6 σ 倍数换算：25%–30% 价外相当于几个 σ√(h/252)"),
        code("""
print("规则换算（IV × 价外幅度 → σ 倍数），h=5：")
display(pl.DataFrame([{"iv": iv, **{f"m={m:.0%}": round(M.sigma_multiple(m, iv, 5), 2) for m in (0.03, 0.05, 0.10, 0.25, 0.30)}}
                      for iv in (0.2, 0.3, 0.6, 1.0, 1.5)]))
print("实测 z = r_settle / (rv20·√(h/252)) 的分位（负数 = 下跌多少个 σ）：")
display(M.margin_table(pairs.drop_nulls("z"), QS, col="z", n_boot=N_BOOT).with_columns((-pl.col("margin")).alias("z_q")))
"""),
        md("## 7 复验：更长窗口\n\n判据：主窗口的安全边际不应明显窄于长窗口；若更窄，说明主窗口恰好平静。"),
        code("""
daily_long = M.load_daily(TICKER, LONG_START, END)
pairs_long = M.build_pairs(daily_long, start=LONG_START + timedelta(days=35), ref=REF, h_max=H_MAX)  # 前 35 天留给 rv20
cmp = pl.concat([M.margin_table(pairs, QS, n_boot=N_BOOT).with_columns(pl.lit("主窗口").alias("window")),
                 M.margin_table(pairs_long, QS, n_boot=N_BOOT).with_columns(pl.lit(f"{pairs_long['t'].min()} 起").alias("window"))])
display(cmp.select("window", "n_weeks", "q", "margin", "ci_lo", "ci_hi"))
display(M.breach_table(pairs_long, MARGINS))
"""),
        md("## 8 结论（自动生成，作为回测的参数）"),
        code("""
t = M.margin_table(pairs, (0.01, 0.025, 0.05), by="h", n_boot=N_BOOT).filter(pl.col("group").cast(pl.Int64).is_between(3, 9))
lines = [f"- h={g}: q=2.5% 边际 {r['margin']:.1%}（90% 区间上沿 {r['ci_hi']:.1%}）"
         for g, r in ((r["group"], r) for r in t.filter(pl.col("q") == 0.025).iter_rows(named=True))]
b = M.breach_table(pairs, LINES)
lines += [f"- 价外 {r['margin']:.0%}：{r['rate']:.1%} 的开仓被击穿，涉及 {r['hit_weeks']}/{r['n_weeks']} 个到期周"
          for r in b.iter_rows(named=True)]
w = M.worst(pairs, 1).row(0, named=True)
lines.append(f"- 最坏：{w['t']} 开仓、{w['E']} 结算，r_settle {w['r_settle']:.1%}，途中最深 {w['r_path']:.1%}")
display(Markdown(f"**{TICKER}（{START} – {END}，参考价 {REF}）**\\n\\n" + "\\n".join(lines)))
"""),
    ], metadata={"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}})


def bt_nb(t: str, p: dict) -> nbf.NotebookNode:
    return nbf.v4.new_notebook(cells=[
        md(f"""
# {t} sell put / put spread 回测（ThetaData 免费档期权 EOD）

每个到期周在收盘开一笔，之后每个收盘检查 80% 止盈，没止盈就按到期日收盘价结算。
**成交**：market = 卖在 bid、买在 ask（默认）；mid = 按中间价（收益上限）。先不计佣金，第 6 节再加。

局限：EOD 盘口是 17:15 ET 的收盘报价，止盈只能按收盘检查（盘中触发会更早，也可能更差），
不模拟提前行权 / 盘后行权。口径见 [研究笔记]({NOTE})。
"""),
        code(f"""
from datetime import date
TICKER = "{t}"
START, END = {COMMON['start']}, {COMMON['end']}
LOOKBACK = {COMMON['lookback']}
MS = {p['ms']}                 # 短腿价外幅度
WIDTHS = {p['widths']}         # None = 现金担保 put；≥1 美元宽度；<1 现价比例
HS = (3, 4, 5)                 # 离到期交易日数（5 = 周五开下周五）
FOCUS = dict(m={p['focus_m']}, h=5)   # 细看的一组
IV_MIN = {p['iv_min']}               # 老K规则：只做 IV ≥ 100%（SOXL）；其余标的不设
TP = 0.8
LADDER = {p['ladder']}          # 第 5 节细看的宽度
SPREAD_W = {p['spread_w']}              # 第 8 节对照"单笔 4%"用的宽度
RULE = dict(tp=TP, iv_min=IV_MIN)     # 除第 4 节（专门对比 IV 过滤）外都用这套规则
FEE = 0.65                     # 每张每腿每次成交（美元）。假设值，按自己券商费率改
"""),
        code(SETUP + "import margin as M, options as O"),
        md("## 1 数据"),
        code("""
daily = M.load_daily(TICKER, LOOKBACK, END)
puts = O.load_put_eod(TICKER, START.replace(day=1), END)
print(f"期权 EOD {puts.height} 行，{puts['date'].n_unique()} 天，{puts['expiration'].n_unique()} 个到期日；"
      f"标的 {daily.height} 天")
weekly = set(M.expiry_calendar(daily['date'].to_list()))
print("挂牌到期日中是周期权（每周最后交易日）的：",
      sum(e in weekly for e in puts['expiration'].unique().to_list()), "/", puts['expiration'].n_unique())
"""),
        md("## 2 单笔对账样例（开仓报价、止盈或到期路径）"),
        code("""
tr = O.backtest(daily, puts, FOCUS["m"], SPREAD_W, FOCUS["h"], start=START, **RULE)
display(O.filled(tr).head(5))
print("跳过原因：", dict(tr.group_by("exit").len().iter_rows()))
"""),
        md("## 3 参数网格（0 佣金、市价成交）\n\n`ann_ret` = Σ盈亏 / Σ(占用资金 × 持有交易日) × 252，相当于错开开仓、资金不闲置时的年化。"
           "`fill_rate` 低说明很多开仓在市价下根本收不到权利金——剩下的样本有选择偏差。"),
        code("""
g = O.grid(daily, puts, MS, WIDTHS, HS, start=START, **RULE)
display(g.select("m", "width", "h", "attempts", "n", "fill_rate", "win_rate", "mean_ret", "worst", "cvar5",
                 "avg_hold", "tp_rate", "itm_rate", "avg_iv", "ann_ret").sort("h", "m", "width"))
print("ann_ret（h=5）：行 = 价外幅度，列 = 宽度")
display(g.filter(pl.col("h") == 5).pivot("width", index="m", values="ann_ret"))
"""),
        md("## 4 成交口径与 IV 过滤的影响（h = FOCUS['h']）"),
        code("""
rows = []
for fill in ("market", "mid"):
    for iv_min in (0.0, IV_MIN) if IV_MIN else (0.0,):
        s = O.grid(daily, puts, MS, WIDTHS, (FOCUS["h"],), start=START, tp=TP, fill=fill, iv_min=iv_min)
        rows.append(s.with_columns(pl.lit(fill).alias("fill"), pl.lit(iv_min).alias("iv_min")))
cmp = pl.concat(rows, how="diagonal")
display(cmp.select("fill", "iv_min", "m", "width", "n", "fill_rate", "win_rate", "mean_ret", "worst", "ann_ret")
           .sort("m", "width", "fill", "iv_min"))
"""),
        md("## 5 错开开仓（h = 3,4,5 合在一起 ≈ 每周三、四、五各开一笔）"),
        code("""
ladder = {}
for w in LADDER:
    name = "CSP" if w is None else f"${w} spread"
    ladder[name] = pl.concat([O.backtest(daily, puts, FOCUS["m"], w, h, start=START, **RULE) for h in HS])
display(pl.DataFrame([{"config": k, **O.summarize(v)} for k, v in ladder.items()], infer_schema_length=None))
O.fig_equity(ladder, title=f"{TICKER} 价外 {FOCUS['m']:.0%}，错开开仓：累计盈亏（每笔 1 手）").show()
"""),
        code("""
O.fig_ret_hist(ladder["CSP"], title=f"{TICKER} CSP 逐笔收益分布（负偏度：多数小赚，少数大亏）").show()
for k, v in ladder.items():
    print(f"最差 5 笔（{k}）：")
    display(O.filled(v).sort("ret").head(5).select("t", "E", "S", "K_short", "K_long", "credit", "exit", "exit_cost", "pnl", "ret"))
"""),
        md("## 6 佣金：spread 越窄，佣金吃掉的越多"),
        code("""
fee_rows = []
for w in WIDTHS:
    tr0 = pl.concat([O.backtest(daily, puts, FOCUS["m"], w, h, start=START, **RULE) for h in HS])
    tr1 = pl.concat([O.backtest(daily, puts, FOCUS["m"], w, h, start=START, fee=FEE, **RULE) for h in HS])
    s0, s1 = O.summarize(tr0), O.summarize(tr1)
    if s1.get("n"):
        fee_rows.append({"width": "CSP" if w is None else str(w), "n": s1["n"], "fee_share": s1["fee_share"],
                         "ann_ret_0fee": s0["ann_ret"], "ann_ret_fee": s1["ann_ret"],
                         "mean_credit_$": O.filled(tr1)["credit"].mean() * 100})
fees = pl.DataFrame(fee_rows)
display(fees)
O.fig_fee_share(fees, title=f"{TICKER} 价外 {FOCUS['m']:.0%}：佣金 ${FEE}/张/腿 占权利金比例").show()
"""),
        md("## 7 盈亏平衡：spread 的权利金/宽度 vs 阶段 1 的击穿率\n\n"
           "亏满时，胜负平衡要求击穿率 < 权利金 / 宽度。把它和日K统计的击穿率（收盘开仓口径）并排。"),
        code("""
pairs_close = M.build_pairs(daily, start=START, ref="close", h_max=10)
be = []
for w in [w for w in WIDTHS if w is not None]:
    for m in MS:
        f = O.filled(pl.concat([O.backtest(daily, puts, m, w, h, start=START, **RULE) for h in HS]))
        if f.is_empty():
            continue
        cw = (f["credit"] / (f["K_short"] - f["K_long"])).mean()
        hit = pairs_close.filter(pl.col("h").is_in(HS))
        be.append({"width": str(w), "m": m, "n": f.height, "credit/width": cw,
                   "stage1_breach": (hit["r_settle"] < -m).mean(), "realized_itm": (f["exit"] == "expiry_itm").mean()})
display(pl.DataFrame(be).with_columns((pl.col("credit/width") > pl.col("stage1_breach")).alias("edge?")))
"""),
        md("## 8 对照三个说法（自动生成）"),
        code("""
s = O.summarize(ladder["CSP"]); s2 = O.summarize(ladder[f"${SPREAD_W} spread"])
per5 = s2["mean_ret"] / s2["avg_hold"] * 5 if s2.get("n") else float("nan")
fs = fees.filter(pl.col("width") != "CSP")
fr = f'{fs["fee_share"].min():.0%} – {fs["fee_share"].max():.0%}' if fs.height else "无成交"
display(Markdown(f'''**{TICKER}，价外 {FOCUS["m"]:.0%}，h ∈ {HS}，市价成交，IV ≥ {IV_MIN:.0%}**

- "年化稳定 25%"（CSP）：实测资金-时间年化 **{s["ann_ret"]:.1%}**，胜率 {s["win_rate"]:.0%}，最差一笔 {s["worst"]:.1%}，n={s["n"]}
- "单笔 5 交易日约 4%"（${SPREAD_W} spread）：实测折算到 5 天 **{per5:.1%}**，胜率 {s2.get("win_rate", float("nan")):.0%}，最差 {s2.get("worst", float("nan")):.0%}，成交率 {s2.get("fill_rate", float("nan")):.0%}
- 注意：ann_ret 是单利年化，持有仅 3–5 天时一笔亏满就能把它拉到 −100% 以下，比较时以逐笔 mean_ret / worst 为主
- "佣金吃掉 10%–25%"：${FEE}/张/腿时，spread 佣金占权利金 **{fr}**
'''))
"""),
    ], metadata={"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}})


def spread_nb(t: str, p: dict) -> nbf.NotebookNode:
    return nbf.v4.new_notebook(cells=[
        md(f"""
# {t} put credit spread：流动性选腿 + VRP 过滤，$25k 账户回测

目标：用 put spread 提高每一轮开仓的资金收益率。只挑流动性好的行权价，按 delta 定安全边际，
用 ThetaData 免费档期权 EOD 回测近 1 年（报告段），再用更早的研发段复验。佣金 $0.65/张/腿/次，起始资金 $25,000。
选参过程与否掉的方向见 [笔记]({NOTE_SPREAD})；spread 与 CSP 的对照、到期 / 止盈 / 长腿的取舍见 [这篇笔记]({NOTE_CSP})。
本 notebook 由 `make_notebooks.py` 生成，逻辑都在 `spread.py`。

局限：
- EOD 盘口是 17:15 ET 的收盘报价，开仓、止盈只能按收盘判断；
- 不模拟提前行权；到期价内的腿按收盘价平仓（收佣金），不接股票；
- 参数是两段一起挑的（取较差那段打分），报告段不是严格的样本外，第 8 节估计了这部分偏差；
- 只用真实数据。期权数据只有 2023-06 以后，没经历过 2018、2022 那样的长熊；第 9 节按"在场仓位同时亏满"给出最坏情况的硬上限。
"""),
        code(f"""
from datetime import date
TICKER = "{t}"
CAPITAL = 25_000
"""),
        code(SETUP + "from dataclasses import replace\nimport numpy as np\nimport spread as SP\n"
                     "DATA = (SP.DEV[0], SP.REPORT[1])   # 标的日线与期权 EOD 的取数范围\n"
                     "print('研发段', SP.DEV, '报告段', SP.REPORT)\nprint(SP.FINAL, '\\nVRP ≥', SP.FINAL_VRP)"),
        md("## 1 数据"),
        code("""
daily, q = SP.load(TICKER, *DATA)
feats = SP.features(daily, q)
ch = SP.Chains(q)
print(f"标的 {daily.height} 天（{daily['date'].min()} – {daily['date'].max()}）；"
      f"put EOD {q.height} 行、{q['date'].n_unique()} 天，到期 ≤ 45 天")
"""),
        md("""
## 2 流动性：哪些 put 能按接近中间价成交

按 |delta| × 离到期自然日分格，看报告段里当日成交量和相对价差 (ask − bid)/mid 的中位数。
远价外（|delta| < 0.10）的 put 价差很宽——旧研究里 25%–30% 价外的窄 spread 收不到权利金，原因在这里。
"""),
        code("""
qr = q.filter(pl.col("date").is_between(*SP.REPORT))
liq = SP.liquidity_map(qr, by="adelta", bins=(0, .05, .10, .15, .20, .25, .30, .35, .40, .50),
                       dte_bins=(0, 3, 7, 10, 14, 18, 30, 45))
print("成交量中位数（行 = |delta|，列 = 离到期自然日）"); display(liq.pivot("dte_b", index="bucket", values="vol_med"))
print("相对价差中位数"); display(liq.pivot("dte_b", index="bucket", values="rel_spread_med"))
"""),
        md("""
## 3 规则（`SP.FINAL`）

- **开仓过滤**：收盘时 VRP = iv_atm − rv20 ≥ 0.15。iv_atm 取离 7 天最近的到期日里、最接近现价那档 put 的 IV；rv20 是 20 日已实现波动率；
- **到期日**：离 21 个自然日最近的挂牌到期日（18–25 天）；
- **短腿（安全边际）**：|delta| 最接近 0.30（±0.05），且当日成交量 ≥ 200、相对价差 ≤ 20%；
- **长腿**：|delta| 最接近 0.10，且当日成交量 ≥ 50。按小数张数算 0.05Δ 与 0.10Δ 相当，但 0.05Δ 的 spread 宽约 30% 现价，
  SOXL 价高时单张最大亏损超过 $25k 账户 8% 的预算、开不出整数张；0.10Δ 宽约 19%，颗粒度够用；
- **成交**：权利金 = 中间价 − 0.5 × 半个对手价宽度，平仓对称；
- **退出**：平仓成本 ≤ 30% 权利金（赚到 70%）就止盈，否则持有到期、按标的收盘价结算。**不设止损**：第 8 节里止损在两段都更差；
- **仓位**：单笔最大亏损 ≤ 权益 8%，在场合计 ≤ 40%，张数向下取整；
- **佣金**：$0.65/张/腿/次，到期价外的腿不收平仓佣金。
"""),
        md("## 4 近 1 年（报告段）"),
        code("""
tr, eq, acct = SP.backtest(ch, daily, feats, period=SP.REPORT, capital=CAPITAL)
bh = SP.buy_hold(daily, *SP.REPORT, capital=CAPITAL)
m_rep, m_bh = SP.metrics(eq, acct, CAPITAL), SP.metrics(bh, pl.DataFrame(), CAPITAL)
_, eq_a, acct_a = SP.backtest(ch, daily, feats, replace(SP.FINAL, risk=0.12, max_risk=0.60), period=SP.REPORT, capital=CAPITAL)
display(SP.metrics_table({"put spread": m_rep, f"买入持有 {TICKER}": m_bh,
                          "激进仓位（单笔 12% / 合计 60%）": SP.metrics(eq_a, acct_a, CAPITAL)}))
skips = dict(tr.filter(pl.col("exit").str.starts_with("skip")).group_by("exit").len().iter_rows())
print(f"满足 VRP 的收盘 {tr.height} 个；选不出腿而跳过 {skips}；其余因仓位上限没开的 {SP.filled(tr).height - acct.height} 个")
"""),
        code("SP.fig_equity(eq, bh, f'买入持有 {TICKER}', CAPITAL, title=f'{TICKER} put spread vs 买入持有：近 1 年（$25k 起）').show()"),
        code("""
SP.fig_monthly(eq, CAPITAL, title="月度收益（近 1 年）").show()
display(SP.monthly_returns(eq, CAPITAL).with_columns(pl.col("date").dt.strftime("%Y-%m"))
        .transpose(include_header=True, column_names="date"))
"""),
        code("""
SP.fig_trades(acct, title="逐笔盈亏（近 1 年，账户口径）").show()
display(acct.sort("t").select("t", "E", "S", "K_short", "K_long", "delta", "credit", "n", "exit", "exit_date", "hold",
                              "pnl_acct", "ror"))
"""),
        md("## 5 每一轮开仓的收益与安全边际（每张口径）"),
        code("""
rs = SP.round_stats(acct, ch)
cols = {"otm": "短腿在现价下方", "be_otm": "盈亏平衡点在现价下方", "long_otm": "长腿在现价下方（亏满点）",
        "width_pct": "宽度 / 现价", "credit_w": "权利金 / 宽度", "spread_roc": "spread 每轮最大收益（归零时）",
        "csp_roc": "同一短腿做 CSP 的每轮收益", "ror": "spread 实际每轮收益"}
display(pl.DataFrame([{"项目": v, "均值": rs[k].mean(), "中位数": rs[k].median(), "最小": rs[k].min(), "最大": rs[k].max()}
                      for k, v in cols.items()]))
"""),
        md("## 6 研发段（`SP.DEV`），同一套参数"),
        code("""
_, eq_d, acct_d = SP.backtest(ch, daily, feats, period=SP.DEV, capital=CAPITAL)
bh_d = SP.buy_hold(daily, *SP.DEV, capital=CAPITAL)
m_dev = SP.metrics(eq_d, acct_d, CAPITAL)
display(SP.metrics_table({"put spread": m_dev, f"买入持有 {TICKER}": SP.metrics(bh_d, pl.DataFrame(), CAPITAL)}))
SP.fig_equity(eq_d, bh_d, f"买入持有 {TICKER}", CAPITAL, title="研发段：put spread vs 买入持有（$25k 起）").show()
print("亏损的交易："); display(acct_d.filter(pl.col("pnl_acct") < 0).sort("t")
                           .select("t", "E", "S", "K_short", "K_long", "credit", "n", "exit", "pnl_acct", "ror"))
"""),
        md("""
## 7 spread 还是 CSP：同一开仓日、同一短腿

CSP 用同一引擎：给每条链加一档行权价 0 的虚拟 put 当长腿（`SP.csp_chains`），佣金按一条腿算。
CSP 的仓位按名义本金：满额现金担保 = 在场行权价 × 100 合计 ≤ 权益（单笔 ≤ 1/4）。
每轮收益两种口径：占用资金口径（spread 的最大亏损 / CSP 的行权价）和账户口径（单笔盈亏 / 开仓日权益）。
"""),
        code("""
chz = SP.csp_chains(ch)
rows = {}
for name, per in (("研发段", SP.DEV), ("报告段", SP.REPORT)):
    runs = {f"spread 单笔 {r:.0%} / 合计 {5 * r:.0%}": SP.backtest(ch, daily, feats, replace(SP.FINAL, risk=r, max_risk=5 * r), period=per, capital=CAPITAL)
            for r in (0.04, 0.08, 0.12)}
    runs |= {f"CSP 名义 {x:.0%}": SP.backtest_csp(chz, daily, feats, notional=x, period=per, capital=CAPITAL) for x in (0.5, 1.0)}
    for k, (_, e, a) in runs.items():
        m = SP.metrics(e, a, CAPITAL)
        ev = dict(zip(e["date"].to_list(), e["equity"].to_list()))
        pr = [x["pnl_acct"] / ev[x["t"]] for x in a.filter(pl.col("pnl_acct").is_not_null()).iter_rows(named=True)]
        rows[(name, k)] = dict(段=name, 方案=k, 年化=m["cagr"], 最大回撤=m["max_dd"], Sharpe=m["sharpe"], 笔数=m["trades"],
                                每轮占用资金收益=a["ror"].mean(), 每轮账户收益=float(np.mean(pr)) if pr else None,
                                平均在场风险=m["avg_at_risk"])
cmp = pl.DataFrame(list(rows.values()))
display(cmp)
"""),
        md("""
读法：spread 每轮在占用资金上赚得多（约 3 倍），但账户口径看，spread 单笔 8% / 合计 40% 与满额 CSP 的收益、回撤、Sharpe 相当——
长腿买的保险本身是负期望，spread 的优势不是"每单位风险更赚钱"，而是：
1. 最大亏损有上限，单张占用资金约是 CSP 的 1/4，$25k 账户在 SOXL 高价时仍能按预算开出整数张（CSP 常常只能开 1 张甚至开不出）；
2. 想要超过现金担保上限的每轮收益（名义 > 100%），只能靠 spread，且亏损有顶。
"""),
        md("""
## 8 稳健性

每次只改一处，其余保持 `SP.FINAL`。判据是两段都不崩：好参数应落在一片平台上，而不是一个尖峰。
"""),
        code("""
V = [("最终参数", {})]
V += [(f"成交 slip={s}", {"slip": s}) for s in (0.0, 0.25, 0.75, 1.0)]
V += [("不做 VRP 过滤", {"vrp": None})] + [(f"VRP ≥ {v}", {"vrp": v}) for v in (0.10, 0.20)]
V += [(f"短腿 Δ{d}", {"delta": d}) for d in (0.25, 0.35)] + [(f"长腿 Δ{d}", {"long_delta": d}) for d in (0.05, 0.15)]
V += [(f"短腿至少价外 {x:.0%}", {"min_otm": x}) for x in (0.08, 0.10, 0.12)]
V += [("10 天到期", {"dte": (8, 10, 14)}), ("14 天到期", {"dte": (11, 14, 18)}), ("30 天到期", {"dte": (25, 30, 35)})]
V += [(f"止盈 {x:.0%}", {"tp": x}) for x in (0.5, 0.9)] + [("不止盈、持有到期", {"tp": None})]
V += [("旧 FINAL：14 天 · 长腿 0.10Δ · 止盈 50%", {"dte": (11, 14, 18), "long_delta": 0.10, "tp": 0.5})]
V += [("止损：亏 1× 权利金", {"sl": 1.0}), ("止损：亏 2× 权利金", {"sl": 2.0}), ("止损：收盘跌破短腿", {"stop_buf": 0.0})]
V += [("短腿流动性放宽：量 ≥ 50、价差 ≤ 30%", {"min_vol": 50, "max_rel_spread": 0.30})]
V += [("长腿成交量不设下限", {"min_vol_long": 0}), ("长腿成交量 ≥ 200", {"min_vol_long": 200})]
V += [("单笔 5% / 合计 30%", {"risk": 0.05, "max_risk": 0.30}), ("单笔 12% / 合计 60%", {"risk": 0.12, "max_risk": 0.60})]
sens = SP.sweep(ch, daily, feats, V, capital=CAPITAL)
display(sens.with_columns(pl.min_horizontal("sharpe_dev", "sharpe_rep").alias("sharpe_worse")))
"""),
        md("""
**参数邻域。** 在最终参数周围同时改四处，扫 90 组：VRP 0.10–0.20 × 14 / 21 / 30 天 × 短腿 0.275–0.325Δ × 长腿 0.05 / 0.10Δ，其余同 `SP.FINAL`。
"""),
        code("""
import itertools
DTE = {14: (11, 14, 18), 21: (18, 21, 25), 30: (25, 30, 35)}
G = [(f"VRP≥{v:g} · {d} 天 · Δ{s:g}/{l:g}", {"vrp": v, "dte": DTE[d], "delta": s, "long_delta": l})
     for v, d, s, l in itertools.product((0.10, 0.125, 0.15, 0.175, 0.20), DTE, (0.275, 0.30, 0.325), (0.05, 0.10))]
grid = (SP.sweep(ch, daily, feats, G, capital=CAPITAL)
        .with_columns(pl.min_horizontal("sharpe_dev", "sharpe_rep").alias("sharpe_worse"))
        .sort("sharpe_worse", descending=True).with_row_index("rank", offset=1))
display(grid.select(
    ((pl.col("total_return_dev") > 0) & (pl.col("total_return_rep") > 0)).mean().alias("两段都赚钱"),
    ((pl.col("sharpe_dev") > 0.5) & (pl.col("sharpe_rep") > 0.5)).mean().alias("两段 Sharpe 都 > 0.5"),
    pl.col("sharpe_worse").median().alias("较差段 Sharpe 中位数"),
    pl.corr("sharpe_dev", "sharpe_rep", method="spearman").alias("两段 Sharpe 秩相关")))
print("最终参数在 90 组里按较差段 Sharpe 排第", grid.filter(pl.col("variant") == "VRP≥0.15 · 21 天 · Δ0.3/0.1")["rank"].item())
display(grid.head(10))
"""),
        md("""
**挑参数带来的乐观偏差。** 两段 Sharpe 的秩相关接近 0，研发段排前 10% 的配置到了报告段并不更好：
细调参数基本是噪声，站得住的是"VRP 过滤 + 0.30Δ 短腿 + 2–4 周到期"这一族。
所以最终参数取平台中间，而不是邻域里排第一的那组。只按研发段 Sharpe 挑出的那组，它在报告段的成绩才是干净的样本外：
"""),
        code("""
top = grid.filter(pl.col("sharpe_dev") >= pl.col("sharpe_dev").quantile(0.9))
print(f"研发段前 10%（{top.height} 组）在报告段的 Sharpe 中位数 {top['sharpe_rep'].median():.2f}；90 组整体 {grid['sharpe_rep'].median():.2f}")
oos = grid.sort("sharpe_dev", descending=True).head(1)
display(oos)
"""),
        md("""
## 9 仓位怎么选

同一套开仓 / 退出规则，只改仓位，研发段 + 报告段连起来跑（$25k、整数张数）。
"在场风险上限"是所有在场仓位同时亏满时的最大损失（占权益）：spread 的亏损有顶，这就是最坏情况的硬上限；
满额 CSP 的上限是 100%（标的归零）。真实数据只有 2023-06 以后，没有经历过 2018 年四季度、2022 年那样的长熊，
所以回撤一栏只代表这段行情，长熊里要按"在场风险上限"做最坏打算。
"""),
        code("""
FULL_NB = (SP.DEV[0], SP.REPORT[1])
size_rows = []
runs = {f"spread 单笔 {r:.0%} / 合计 {5 * r:.0%}": SP.backtest(ch, daily, feats, replace(SP.FINAL, risk=r, max_risk=5 * r), period=FULL_NB, capital=CAPITAL)
        for r in (0.02, 0.04, 0.06, 0.08, 0.12)}
runs |= {f"CSP 名义 {x:.0%}": SP.backtest_csp(chz, daily, feats, notional=x, period=FULL_NB, capital=CAPITAL) for x in (0.5, 1.0)}
for k, (_, e, a) in runs.items():
    m = SP.metrics(e, a, CAPITAL)
    size_rows.append(dict(方案=k, 年化=m["cagr"], 最大回撤=m["max_dd"], Sharpe=m["sharpe"], 笔数=m["trades"],
                          最差月份=SP.monthly_returns(e, CAPITAL)["m_ret"].min(), 在场风险峰值=(e["at_risk"] / e["equity"]).max()))
display(pl.DataFrame(size_rows))
"""),
        md("## 10 结论（自动生成）"),
        code("""
r = rs.select(pl.col("spread_roc").median(), pl.col("csp_roc").median(), pl.col("otm").mean(), pl.col("be_otm").mean()).row(0)
s1 = sens.filter(pl.col("variant") == "成交 slip=1.0").row(0, named=True)
o = oos.row(0, named=True)
c, f = rows[("报告段", "CSP 名义 100%")], rows[("报告段", "spread 单笔 8% / 合计 40%")]
display(Markdown(f'''**{TICKER} put credit spread，$25k 起，{SP.REPORT[0]} – {SP.REPORT[1]}**

- 近 1 年：总收益 **{m_rep["total_return"]:.1%}**，最大回撤 **{m_rep["max_dd"]:.1%}**，Sharpe {m_rep["sharpe"]:.2f}，{m_rep["trades"]} 笔、胜率 {m_rep["win_rate"]:.0%}，佣金 ${m_rep["fees"]:,.0f}；同期买入持有 {m_bh["total_return"]:.0%}、最大回撤 {m_bh["max_dd"]:.0%}
- 研发段同参数：年化 {m_dev["cagr"]:.1%}，最大回撤 {m_dev["max_dd"]:.1%}，Sharpe {m_dev["sharpe"]:.2f}
- 样本外参照（只按研发段挑参：{o["variant"]}）：报告段总收益 {o["total_return_rep"]:.1%}，最大回撤 {o["max_dd_rep"]:.1%}，Sharpe {o["sharpe_rep"]:.2f}
- 参数邻域 90 组：两段都赚钱的占 {grid.select(((pl.col("total_return_dev") > 0) & (pl.col("total_return_rep") > 0)).mean()).item():.0%}，较差段 Sharpe 中位数 {grid["sharpe_worse"].median():.2f}
- 每一轮：spread 到期归零能赚最大亏损的 {r[0]:.1%}（中位数），同一短腿做 CSP 只有 {r[1]:.1%}
- 同信号满额 CSP（报告段）：年化 {c["年化"]:.1%}，最大回撤 {c["最大回撤"]:.1%}，Sharpe {c["Sharpe"]:.2f}；spread（`SP.FINAL`）年化 {f["年化"]:.1%}，最大回撤 {f["最大回撤"]:.1%}，Sharpe {f["Sharpe"]:.2f}
- 安全边际：短腿平均在现价下方 {r[2]:.1%}，盈亏平衡点在下方 {r[3]:.1%}
- 全按对手价成交（slip = 1）：报告段总收益 {s1["total_return_rep"]:.1%}、最大回撤 {s1["max_dd_rep"]:.1%}；研发段年化 {s1["cagr_dev"]:.1%}
'''))
"""),
    ], metadata={"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}})


KINDS = {"margin": margin_nb, "bt": bt_nb, "spread": spread_nb}


def main(argv: list[str]) -> None:
    run = "--run" in argv
    args = [a for a in argv if not a.startswith("--")]
    kinds = [a for a in args if a in KINDS] or list(KINDS)
    names = [a for a in args if a not in KINDS] or list(TICKERS)
    for t in names:
        for kind in kinds:
            if kind == "spread" and t not in SPREAD:
                continue
            nb = KINDS[kind](t, TICKERS[t])
            path = HERE / f"{kind}_{t}.ipynb"
            if run:
                from nbclient import NotebookClient
                NotebookClient(nb, timeout=900, kernel_name="python3",
                               resources={"metadata": {"path": str(HERE)}}).execute()
            nbf.write(nb, path)
            print("wrote", path.name)


if __name__ == "__main__":
    main(sys.argv[1:])
