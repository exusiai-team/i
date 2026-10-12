# VS15IXR 对 VS15

**VS15IXR 对 VS15：不算进步**（年化 20.7% vs 44.9%，回撤 -51.8% vs -13.4%，Calmar 0.40 vs 3.35）

- ✅ OOS 也更好：35.2% / -8.8% vs 70.2% / -13.9%
- ❌ $1M 也成立：年化 20.7% vs 43.4%，回撤 -45.2% vs -18.7%，Calmar 0.46 vs 2.33
- ❌ 同跌 12% 不更深（IS）：-51% vs -51%
- ❌ 同跌 3% 不更深（IS）：-32% vs -30%
- ❌ 去掉最好一笔仍更好：年化 20.0% vs 44.9%，回撤 -51.8% vs -13.4%，Calmar 0.39 vs 3.35
- ❌ 去掉最好一周仍更好：年化 17.1% vs 44.9%，回撤 -58.3% vs -13.4%，Calmar 0.29 vs 3.35
- ❌ 逐年多数不差：3 / 7 年不差
- ❌ 统计上站得住（IS 配对）：配对置信度 0.0848, DSR 2.673149474122268e-07（N = 667）
- — 向前滚动也成立：策略没有 select，不适用
- ✅ 不靠单条流：最大一条流 iwm_fri2_d25_w2~mrut 占已了结盈利 46%

## 记录 28 底线：IS 与全段 × $25k / $1M

| 段 | 新 年化 / 回撤 / Calmar | 原 年化 / 回撤 / Calmar | 年化与 Calmar 都不降低 |
|---|---|---|---|
| 全段 $25k | 20.7% / -51.8% / 0.40 | 44.9% / -13.4% / 3.35 | ❌ |
| IS $25k | 17.2% / -51.8% / 0.33 | 39.8% / -13.4% / 2.96 | ❌ |
| 全段 $1M | 20.7% / -45.2% / 0.46 | 43.4% / -18.7% / 2.33 | ❌ |
| IS $1M | 18.2% / -45.2% / 0.40 | 38.8% / -18.7% / 2.08 | ❌ |

## 容量（迷你指数单的张数对开仓那一分钟的盘口量）

| 本金 | 迷你指数单 | 有盘中报价 | 张数 > 盘口量 | 占比 | 张数中位数 | 短腿 bid size 中位数 | 长腿 ask size 中位数 |
|---|---|---|---|---|---|---|---|
| $25k | 240 | 240 | 51 | 21% | 3.0 | 20.0 | 43.5 |
| $1M | 257 | 257 | 207 | 81% | 120.0 | 21.0 | 45.0 |

## 全段 $25k 各流开在哪个合约、怎么出场

| stream | u | exit | n | pnl |
|---|---|---|---|---|
| iwm_fri2_d25_w2 | MRUT | expiry | 78 | 56706.0 |
| iwm_fri2_d25_w2 | MRUT | stop | 4 | -32230.0 |
| iwm_fri2_d25_w2 | RUTW | expiry | 1 | 339.0 |
| iwm_mon1_d25_w8 | MRUT | expiry | 46 | -2986.0 |
| iwm_mon2_d10_w8 | MRUT | expiry | 112 | -774.0 |
| spy_fri2_d15_w2 | SPY | buyback+expiry | 5 | -2033.0 |
| spy_fri2_d15_w2 | SPY | expiry | 76 | 27911.0 |
| spy_fri2_d15_w2 | SPY | stop | 4 | -3469.0 |
| spy_fri5_d20_w8 | SPY | buyback+expiry | 1 | -36.0 |
| spy_fri5_d20_w8 | SPY | expiry | 3 | 392.0 |
| spy_fri5_d20_w8 | SPY | tp | 20 | 1441.0 |
| spy_thu6_d40_w16 | SPY | buyback+expiry | 18 | -7941.0 |
| spy_thu6_d40_w16 | SPY | expiry | 23 | 7645.0 |
| spy_thu6_d40_w16 | SPY | stop | 11 | -16641.0 |
| spy_thu6_d40_w16 | SPY | tp | 91 | 21162.0 |

## 原档 VS15 全段 $25k

| stream | u | exit | n | pnl |
|---|---|---|---|---|
| iwm_fri2_d25_w2 | IWM | buyback+expiry | 17 | -35657.0 |
| iwm_fri2_d25_w2 | IWM | expiry | 81 | 223301.0 |
| iwm_fri2_d25_w2 | IWM | stop | 4 | -17608.0 |
| iwm_fri2_d25_w2 | RUTW | expiry | 1 | 339.0 |
| iwm_mon1_d25_w8 | IWM | buyback+expiry | 20 | -5547.0 |
| iwm_mon1_d25_w8 | IWM | expiry | 43 | 19860.0 |
| iwm_mon2_d10_w8 | IWM | buyback+expiry | 9 | -3870.0 |
| iwm_mon2_d10_w8 | IWM | expiry | 96 | 5716.0 |
| spy_fri2_d15_w2 | SPY | buyback+expiry | 6 | -2984.0 |
| spy_fri2_d15_w2 | SPY | expiry | 64 | 15448.0 |
| spy_fri2_d15_w2 | SPY | stop | 3 | -2294.0 |
| spy_fri5_d20_w8 | SPY | buyback+expiry | 1 | -36.0 |
| spy_fri5_d20_w8 | SPY | expiry | 1 | 136.0 |
| spy_fri5_d20_w8 | SPY | tp | 16 | 972.0 |
| spy_thu6_d40_w16 | SPY | buyback+expiry | 19 | -24834.0 |
| spy_thu6_d40_w16 | SPY | expiry | 24 | 15682.0 |
| spy_thu6_d40_w16 | SPY | stop | 12 | -38979.0 |
| spy_thu6_d40_w16 | SPY | tp | 99 | 41471.0 |