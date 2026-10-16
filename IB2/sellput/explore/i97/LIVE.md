# IWMWG60 实盘：怎么开仓、怎么平仓

默认档 IWMWG60，c = 0.5。时间写成 **北京时间（美东）**；美国 11-01 切冬令时后，北京时间整体晚 1 小时。

## 一、开仓

### 周五单（主力）：北京周六 01:30（美东周五 13:30）

1. **能不能开**：周四收盘为止 IWM 60 日已实现波动 < 26%，且下周一不休市。本周算出来 13.7%，可以开（见附录 A）。本周头条风险偏高，第一次实盘建议 `size` 加 `--c 0.3`（见附录 E）。
2. **选腿**：IWM put，到期选**下周二**（本周是 10-20）。
   - 卖：Delta 最接近 **−0.25** 的行权价；
   - 买：不高于 **短腿 − 2% × IWM 现价** 的最高行权价。例：现价 275、短腿 270 → 270 − 5.5 = 264.5 → 买 264。
3. **限价**（每组收的权利金）：
   ```
   对手价 = 短腿 bid − 长腿 ask
   中间价 = 短腿 (bid+ask)/2 − 长腿 (bid+ask)/2
   限价   = (中间价 + 对手价) / 2，向下取整到 0.01
   ```
   例：短腿 0.95 / 1.00，长腿 0.38 / 0.42 → 对手价 0.53，中间价 0.575 → 挂 **0.55**。
4. **张数**：
   ```
   cd IB2
   python -B sellput/explore/i97/paper.py size --equity <昨日收盘净值> --spot <IWM 现价> --ks <短腿> --kl <长腿> --credit <限价>
   ```
   例：$25k、现价 275、270/264、收 0.55 → 12 组。
5. **下单**：IBKR 用组合单 **SELL Bull Put Spread**（卖短腿、买长腿，1 : 1），LMT 填上面的限价。预览里要显示收权利金（credit）。
6. **挂到北京 01:59（美东 13:59）**，没成交就撤单，这周不开，**不追价**。

### 周一单（补充）：北京周二 01:30（美东周一 13:30）

- 条件：周五收盘 VIX ≤ 30，周一到周二之间没有 FOMC。
- 选腿、限价、下单都和周五单一样，到期是**同一个周二**。
- 张数要把周五那组算进去，算出 0 组就不开：
  ```
  python -B sellput/explore/i97/paper.py size --monday --equity <周五收盘净值> --spot <现价> --ks <短腿> --kl <长腿> --credit <限价> --book <周五短腿>,<周五长腿>,<周五组数>
  ```

## 二、平仓

只有两个时点要看，其余时间不动。

### 1. 停损：北京周二 03:50–03:59（美东周一收盘前）

只管周五单（周一单当天开、第二天到期，不用停损）。

- 平仓成本 = 短腿 ask − 长腿 bid；
- **平仓成本 ≥ 4 × 开仓收的权利金** → 整组买回平掉；否则不动。
- 例：开仓收 0.55 → 线是 2.20。

### 2. 到期：北京周三 03:50（美东周二 15:50）

看 IWM 现价 F：

| F 在哪 | 做什么 |
|---|---|
| F ≥ 短腿 × 1.0025 | 不动，两条腿作废，权利金全收 |
| 长腿 < F < 短腿 × 1.0025 | **只买回短腿**（单腿市价 BUY to close），长腿让它作废 |
| F ≤ 长腿 | 不动，两条腿到期互相抵消，亏满一组 |

例：短腿 270 → 270 × 1.0025 = 270.68；F 在 264–270.68 之间就买回 270P。

---

## 附录

### A. 本周门槛（10-16）

RV60 = 最后 61 个收盘价的对数收益，样本标准差 × √252。本地日线到 10-09，后面几天的收盘价从网页查得：

| 日期 | IWM 收盘 | 来源 |
|---|---|---|
| 10-09 | 278.94 | 本地 `data/yf/IWM.parquet` |
| 10-12 | 277.90 | [Gotrade](https://www.heygotrade.com/en/us-stock/iwm/) |
| 10-13 | 276.70 | [Investing.com](https://www.investing.com/etfs/ishares-russell-2000-index-etf) |
| 10-14 | 271.37 | [Macrotrends](https://www.macrotrends.net/stocks/charts/IWM/ishares-russell-2000-etf/stock-price-history) |
| 10-15 | 275.08 | [Yahoo Finance](https://finance.yahoo.com/quote/IWM/) |

RV60 = 13.7%，远低于 26%，可以开。VIX 10-15 收在约 16.45（[Cboe](https://www.cboe.com/tradable-products/vix)），下一次 FOMC 在 10-27/28，周一单的条件也满足。

### B. 回测核对

2026-10-16 重跑（只读本地数据），12 项汇总指标和 `scripts/results.csv` 逐位一致，按 AGENTS 七.1 认定回测没问题。复现：`python -B sellput/explore/i97/verify.py`。

| | 年化 | 最大回撤 | Calmar |
|---|---|---|---|
| 全段 $25k（2020-12 → 2026-09-23） | 52.1% | −8.9% | 5.85 |
| OOS（2025-09-25 →） | 155.5% | −8.3% | 18.8 |
| 挂牌起（2024-04-19 →） | 172.5% | −8.9% | 19.4 |

`size` 和回测 09-18 那笔对上了：$25k 下 10 组，按回测当时的权益算 116 组，和回测成交相同。

### C. 风险

- c = 0.5 时，每个周末最多亏约 25% 权益（价差全亏），周一跳空跌 3–4% 就会到这个数；同跌 12% 约亏 41%。
- 回测亏得最多的几笔都在平静期，门槛挡不住：2026-05-15 −6.4%、07-06 −5.6%、08-14 −4.3%、09-11 −3.7%。
- 想保守，把 `size` 加上 `--c 0.2` 或 `--c 0.3`（每个周末最多亏 10% 或 15%）。
- 回测没有模拟盘后（16:00 以后）大跌把价外短腿推进价内后被行权；遇到要留意 IBKR 的行权通知。

### D. 细节

- 张数取三者最小：尾部预算（IWM 同跌 2–12% 时到期亏损 ≤ c × min(1, √(跌幅/12%)) × 权益，通常卡在 3–4%）、比例（0.4864 × 权益 ÷ 每组最大亏损）、在场最大亏损 ≤ 权益。
- Delta 回测用平价远期加 Black-76 算，IBKR 链上的 Delta 足够接近；两个行权价一样近时，取更价外的那个。
- 停损回测用收盘盘口判断，实盘在收盘前几分钟看，差别很小。
- 佣金 $0.65 / 张 / 腿。
- 成交后按 `paper_fills_template.csv` 的格式记一行（`date,tag,qty,net,filled_at`，net 写负数），以后用 `paper.py compare` 跟回测对账。
- 规则出处：[strategy/iwmw.py](../../../strategy/iwmw.py)、[scripts/plugin/weekday.py](../../../scripts/plugin/weekday.py)、[RESULT.md](../../../RESULT.md)。

### E. 本周跳空风险（10-16 判断）

**结论：风险偏高，但没到不该开仓的程度。** IWM 自己最近很平静（RV60 13.7%），但宏观和地缘的头条比较密集。估计周五 → 周二 1σ 约 1.7–2.0%（IWM 约 ±$5），跌 ≥ 3% 约 4–5%、跌 ≥ 4% 约 2%，大约是平常的 1.5 倍。

**历史幅度**（IWM 真实日线 2000 年起，周五收盘 → 周二收盘，只看标的涨跌，不合成期权）：

| 状态 | 周数 | 1σ | 跌 ≥ 2% | 跌 ≥ 3% | 跌 ≥ 4% | 最差 |
|---|---|---|---|---|---|---|
| 全部 | 1174 | 1.95% | 11.2% | 4.4% | 2.3% | −11.0% |
| RV60 < 26%（策略会开的周） | 948 | 1.68% | 9.7% | 2.7% | 1.05% | −7.1% |
| RV60 < 16%（像现在这么平静） | 276 | 1.34% | 7.2% | 2.2% | 1.09% | −6.5% |

平静时 1σ 更小，但跌 ≥ 4% 的概率没有跟着降。最惨的几次都是突发事件：2020-02-21 疫情 −6.5%、2015-08-21 人民币贬值 −4.6%。

**换成今晚的仓位**（示意：IWM 275、270/264、12 组、$25k、收 0.55，c = 0.5）：

| 到周二收盘 IWM 跌 | 账户 |
|---|---|
| < 2% | 赚权利金约 +2.6% |
| 3% | 约 −13% |
| ≥ 4% | 约 −26%（亏满） |

周一收盘停损能挡掉一部分"周一跌、周二继续跌"的情况，挡不住周一开盘直接跳空。

**近期风险点**：
- **利率**：9 月 CPI、PPI 都超预期（PPI 同比 6.3%），10 年期美债 5.28%，市场认为 10-28 FOMC 加息的可能性大约五五开。小盘股对利率最敏感，10-14 罗素 2000 跌了 2.2%。
- **伊朗 / 霍尔木兹**：本周袭船次数是开战以来最多的，布伦特原油 $104–107，是"周末出新闻、周一跳空"最典型的来源。正面因素：特朗普说 11 月中期选举前不打击伊朗。
- **AI 和信贷**：费城半导体指数回调超过 10%，CoreWeave 传出要"救助"，Kospi 单日跌 8%。主要冲击科技股，传到小盘股要弱一些。
- **排期数据**：周一、周二只有房地产数据，比较轻；Netflix 等周二盘后发财报，不影响这一单。

**建议**：规则上照常开。回测试过 283 个单因子门槛，没有一个能提前挡住平静期的大亏，所以因为新闻跳过不开，回测里找不到依据。考虑到这是第一次实盘、头条风险又集中，建议今晚用 **`--c 0.3`**：最多亏约 15%，跌 3% 时约 −8%，收益大致降到六成。跑顺了再回到 0.5。要不要降，由你决定。

来源：[Schaeffer's](https://www.schaeffersresearch.com/content/news/2026/10/15/the-week-ahead-earnings-season-heats-up-on-wall-street)、[TheStreet 10-14](https://www.thestreet.com/stock-market-today/stock-market-today-dow-jones-sp-500-nasdaq-updates-oct-14-2026)、[TheStreet 10-15](https://www.thestreet.com/stock-market-today/stock-market-today-dow-jones-sp-500-nasdaq-updates-oct-15-2026)、[Invezz](https://invezz.com/news/2026/10/14/nasdaq-closes-1-8-lower-as-as-hotter-cpi-fuels-fed-rate-hike-fears/)、[Forbes](https://www.forbes.com/sites/fionariley/2026/10/15/tech-selloff-extends-on-hot-inflation-data-ai-spending-woes/)、[Bloomberg](https://www.bloomberg.com/news/articles/2026-10-15/stock-market-today-dow-s-p-live-updates)、[Euronews](https://www.euronews.com/2026/10/14/oil-prices-rise-after-reported-attacks-on-ships-in-strait-of-hormuz)、[Al Jazeera](https://www.aljazeera.com/news/2026/10/14/iran-steps-up-hormuz-surveillance-attacks-soar-oil-flows-crash-again)、[The National](https://www.thenationalnews.com/business/energy/2026/10/08/oil-prices-rise-on-potential-us-strikes-in-iran-ahead-of-midterm-polls/)、[CNBC](https://www.cnbc.com/2026/10/08/oil-prices-today-brent-wti-hormuz.html)。
