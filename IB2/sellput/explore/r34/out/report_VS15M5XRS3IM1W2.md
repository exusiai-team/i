# R34：VS15M5XRS3IM1W2 盈亏拆解

## 1. 按流 × 段

| tag | sample | n | pnl | win | worst | sum_pct | worst_pct |
|---|---|---|---|---|---|---|---|
| iwm_fri2_d25_w2 | IS | 59 | 149,509 | 0.966 | -2,649 | 1.448 | -0.025 |
| iwm_fri2_d25_w2 | OOS | 37 | 243,395 | 0.865 | -27,499 | 0.712 | -0.063 |
| iwm_mon1_d25_w2 | IS | 33 | 18,293 | 0.788 | -865 | 0.157 | -0.009 |
| iwm_mon1_d25_w2 | OOS | 23 | 11,382 | 0.652 | -26,388 | 0.062 | -0.056 |
| iwm_mon2_d10_w8 | IS | 85 | 2,486 | 0.929 | -552 | 0.043 | -0.022 |
| iwm_mon2_d10_w8 | OOS | 7 | 997 | 0.857 | -116 | 0.003 | -0.000 |
| spy_fri2_d15_w2 | IS | 66 | 15,941 | 0.939 | -1,900 | 0.471 | -0.045 |
| spy_fri2_d15_w2 | OOS | 11 | 11,202 | 1.000 | 29.700 | 0.034 | 0.000 |
| spy_fri5_d20_w8 | IS | 39 | 1,352 | 0.949 | -644 | 0.029 | -0.015 |
| spy_fri5_d20_w8 | OOS | 12 | 4,556 | 0.917 | -175 | 0.014 | -0.000 |

## 按流 × 年（单笔损益 / 前一日权益 之和）

| tag | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|
| iwm_fri2_d25_w2 | 0.000 | 0.000 | 0.000 | 0.774 | 0.850 | 0.537 |
| iwm_mon1_d25_w2 | 0.000 | 0.000 | 0.000 | 0.026 | 0.169 | 0.024 |
| iwm_mon2_d10_w8 | -0.016 | 0.018 | 0.016 | 0.018 | 0.008 | 0.002 |
| spy_fri2_d15_w2 | 0.000 | 0.015 | 0.436 | 0.019 | 0.011 | 0.024 |
| spy_fri5_d20_w8 | 0.007 | 0.000 | 0.024 | -0.006 | 0.008 | 0.010 |

## 出场方式

| tag | exit | n | pnl |
|---|---|---|---|
| iwm_fri2_d25_w2 | buyback+expiry | 16 | -56,037 |
| iwm_fri2_d25_w2 | expiry | 80 | 448,941 |
| iwm_mon1_d25_w2 | buyback+expiry | 22 | -32,550 |
| iwm_mon1_d25_w2 | expiry | 34 | 62,225 |
| iwm_mon2_d10_w8 | buyback+expiry | 9 | -1,932 |
| iwm_mon2_d10_w8 | expiry | 83 | 5,415 |
| spy_fri2_d15_w2 | buyback+expiry | 6 | -3,050 |
| spy_fri2_d15_w2 | expiry | 70 | 31,000 |
| spy_fri2_d15_w2 | stop | 1 | -808 |
| spy_fri5_d20_w8 | buyback+expiry | 3 | -1,462 |
| spy_fri5_d20_w8 | expiry | 3 | 1,609 |
| spy_fri5_d20_w8 | tp | 45 | 5,761 |

## 2. 按流 × 持有时段（美元；fri_intraday = 开仓到开仓日收盘，mon_day = 中间持有日盘中）

| tag | sample | fri_intraday | expiry_day | open_fees | expiry_residual | mon_day | overnight_gap | close_residual | entry_edge | weekend_gap |
|---|---|---|---|---|---|---|---|---|---|---|
| iwm_fri2_d25_w2 | IS | 9,323 | 62,486 | -4,389 | 10,664 | 64,510 | 1,161 | 0.000 | -4,818 | 10,571 |
| iwm_fri2_d25_w2 | OOS | -24,909 | 67,089 | -8,121 | -1,963 | 100,121 | 8,908 | 0.000 | -13,226 | 115,495 |
| iwm_mon1_d25_w2 | IS | 2,491 | 13,234 | -697 | -749 | 0.000 | 4,644 | 0.000 | -630 | 0.000 |
| iwm_mon1_d25_w2 | OOS | 12,840 | 40,570 | -2,005 | -1,056 | 0.000 | -37,132 | 0.000 | -1,836 | 0.000 |
| iwm_mon2_d10_w8 | IS | 464 | 1,210 | -303 | -493 | 1,003 | 907 | 0.000 | -302 | 0.000 |
| iwm_mon2_d10_w8 | OOS | 188 | 112 | -53.300 | -59.650 | 344 | 525 | 0.000 | -59.500 | 0.000 |
| spy_fri2_d15_w2 | IS | 954 | 7,353 | -790 | -3,245 | 8,340 | 210 | -19.800 | -660 | 3,799 |
| spy_fri2_d15_w2 | OOS | -343 | 5,832 | -265 | -9.650 | 1,703 | 5,945 | 0.000 | -921 | -739 |
| spy_fri5_d20_w8 | IS | 26.000 | 584 | -57.200 | 20.050 | 1,472 | -731 | -95.500 | -128 | 262 |
| spy_fri5_d20_w8 | OOS | -120 | 1,520 | -66.300 | 524 | -311 | 3,562 | -97.600 | -276 | -180 |

## 3. 定仓卡在哪一道（走到定仓的开仓次数；mean_frac = 最后张数 / 比例张数）

| stream | bind | n | mean_frac |
|---|---|---|---|
| iwm_fri2_d25_w2 | ratio | 1 | 1.000 |
| iwm_fri2_d25_w2 | tail | 101 | 0.475 |
| iwm_mon1_d25_w2 | ratio | 2 | 1.000 |
| iwm_mon1_d25_w2 | tail | 112 | 0.082 |
| iwm_mon2_d10_w8 | ratio | 49 | 1.000 |
| iwm_mon2_d10_w8 | tail | 130 | 0.102 |
| spy_fri2_d15_w2 | ratio | 6 | 1.000 |
| spy_fri2_d15_w2 | tail | 156 | 0.264 |
| spy_fri5_d20_w8 | ratio | 47 | 1.000 |
| spy_fri5_d20_w8 | tail | 49 | 0.117 |

## 4. 最大亏损 20 笔（pct = 损益 / 平仓前一日权益）

| opened | closed | tag | qty | q_ratio | q_tail | bind | open_net | pnl | pct | exit | path |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-05-15 13:38:00 | 2026-05-19 16:00:00 | iwm_fri2_d25_w2 | 210 | 526 | 210 | tail | -0.710 | -27,499 | -0.063 | buyback+expiry | entry_edge:-630; fri_intraday:-8190; open_fees:-273; weekend_gap:+12600; mon_day:-6405; overnight_gap:-28980; expiry_day:+7455; expiry_residual:-3076 |
| 2026-07-06 13:30:00 | 2026-07-07 16:00:00 | iwm_mon1_d25_w2 | 197 | 310 | 197 | tail | -0.380 | -26,388 | -0.056 | buyback+expiry | entry_edge:-296; fri_intraday:-1477; open_fees:-256; overnight_gap:+1182; expiry_day:-28368; expiry_residual:+2827 |
| 2024-02-09 15:50:00 | 2024-02-13 16:00:00 | spy_fri2_d15_w2 | 10 | 16 | 10 | tail | -0.300 | -1,900 | -0.045 | buyback+expiry | weekend_gap:+50; overnight_gap:-1515; expiry_day:+675; expiry_residual:-1167 |
| 2026-08-14 13:31:00 | 2026-08-18 16:00:00 | iwm_fri2_d25_w2 | 196 | 451 | 196 | tail | -0.400 | -21,942 | -0.043 | buyback+expiry | entry_edge:-392; fri_intraday:+1274; open_fees:-255; weekend_gap:-1470; mon_day:+3724; overnight_gap:-4998; expiry_day:-27440; expiry_residual:+7615 |
| 2026-09-11 13:31:00 | 2026-09-15 16:00:00 | iwm_fri2_d25_w2 | 235 | 641 | 235 | tail | -0.440 | -18,083 | -0.037 | buyback+expiry | entry_edge:-587; fri_intraday:-2585; open_fees:-306; weekend_gap:-6227; mon_day:+6933; overnight_gap:+705; expiry_day:-5405; expiry_residual:-10610 |
| 2024-03-01 15:50:00 | 2024-03-05 16:00:00 | spy_fri2_d15_w2 | 9 | 12 | 9 | tail | -0.240 | -1,350 | -0.033 | buyback+expiry | mon_day:+117; overnight_gap:-81; expiry_day:-176; expiry_residual:-1198 |
| 2022-12-02 15:50:00 | 2022-12-05 16:00:00 | spy_fri2_d15_w2 | 6 | 6 | 8 | ratio | -0.340 | -808 | -0.032 | stop | weekend_gap:-135; mon_day:-672 |
| 2025-12-26 13:30:00 | 2025-12-30 16:00:00 | iwm_fri2_d25_w2 | 125 | 353 | 125 | tail | -0.390 | -7,244 | -0.026 | buyback+expiry | entry_edge:-188; fri_intraday:+1625; open_fees:-162; weekend_gap:-2125; mon_day:+625; overnight_gap:+1188; expiry_day:-6812; expiry_residual:-1394 |
| 2025-02-28 13:30:00 | 2025-03-04 16:00:00 | iwm_fri2_d25_w2 | 68 | 147 | 68 | tail | -0.540 | -2,649 | -0.025 | buyback+expiry | entry_edge:-68; fri_intraday:+2176; open_fees:-88; weekend_gap:+748; mon_day:-5134; overnight_gap:-9928; expiry_day:+11662; expiry_residual:-2016 |
| 2021-10-25 13:30:00 | 2021-10-27 16:00:00 | iwm_mon2_d10_w8 | 3 | 3 | 6 | ratio | -0.160 | -552 | -0.022 | buyback+expiry | expiry_day:-578; expiry_residual:+84 |
| 2025-12-12 13:30:00 | 2025-12-16 16:00:00 | iwm_fri2_d25_w2 | 136 | 240 | 136 | tail | -0.590 | -4,345 | -0.016 | buyback+expiry | entry_edge:-204; fri_intraday:-3264; open_fees:-177; weekend_gap:+4896; mon_day:-8364; overnight_gap:+2312; expiry_day:+136; expiry_residual:+320 |
| 2024-04-12 15:51:00 | 2024-04-19 16:00:00 | spy_fri5_d20_w8 | 1 | 1 | 4 | ratio | -1.340 | -643 | -0.015 | buyback+expiry | weekend_gap:+78; mon_day:-228; overnight_gap:+87; mon_day:-145; overnight_gap:+90; mon_day:-66; expiry_day:-312; expiry_residual:-165 |
| 2026-08-31 13:30:00 | 2026-09-01 16:00:00 | iwm_mon1_d25_w2 | 207 | 507 | 207 | tail | -0.320 | -7,235 | -0.014 | buyback+expiry | entry_edge:-207; fri_intraday:+4450; open_fees:-269; overnight_gap:-4554; expiry_day:-3105; expiry_residual:-3550 |
| 2021-11-29 13:30:00 | 2021-12-01 16:00:00 | iwm_mon2_d10_w8 | 3 | 3 | 7 | ratio | -0.310 | -294 | -0.012 | buyback+expiry | overnight_gap:-56; overnight_gap:+188; expiry_day:-398 |
| 2022-01-03 13:30:00 | 2022-01-05 16:00:00 | iwm_mon2_d10_w8 | 2 | 2 | 6 | ratio | -0.210 | -288 | -0.012 | buyback+expiry | expiry_day:-301 |
| 2022-04-04 13:31:00 | 2022-04-06 16:00:00 | iwm_mon2_d10_w8 | 2 | 2 | 7 | ratio | -0.200 | -252 | -0.010 | buyback+expiry | mon_day:-131; overnight_gap:-96; expiry_day:-148; expiry_residual:+100 |
| 2025-01-06 13:30:00 | 2025-01-07 16:00:00 | iwm_mon1_d25_w2 | 5 | 81 | 5 | tail | -0.270 | -865 | -0.009 | buyback+expiry | fri_intraday:-162; overnight_gap:+168; expiry_day:-428; expiry_residual:-431 |
| 2022-09-12 13:30:00 | 2022-09-14 16:00:00 | iwm_mon2_d10_w8 | 3 | 3 | 7 | ratio | -0.260 | -216 | -0.009 | buyback+expiry | overnight_gap:-206; mon_day:-268; overnight_gap:+118; expiry_day:+393; expiry_residual:-252 |
| 2025-10-06 13:30:00 | 2025-10-07 16:00:00 | iwm_mon1_d25_w2 | 9 | 278 | 9 | tail | -0.230 | -1,566 | -0.007 | buyback+expiry | fri_intraday:-153; overnight_gap:+94; expiry_day:-1098; expiry_residual:-388 |
| 2023-04-24 13:30:00 | 2023-04-26 16:00:00 | iwm_mon2_d10_w8 | 1 | 7 | 1 | tail | -0.120 | -216 | -0.007 | buyback+expiry | mon_day:-75; expiry_day:-92 |

## 5. 前 5 个回撤段（段内平仓的各流损益）

| peak | trough | dd | iwm_mon2_d10_w8 | iwm_mon1_d25_w2 | iwm_fri2_d25_w2 | spy_fri5_d20_w8 | spy_fri2_d15_w2 |
|---|---|---|---|---|---|---|---|
| 2026-06-30 | 2026-07-13 | -0.084 | -116 | -26,388 | 0.000 | 0.000 | 0.000 |
| 2024-07-30 | 2024-08-05 | -0.084 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 2026-08-17 | 2026-09-15 | -0.080 | 0.000 | -7,235 | -31,198 | 38.850 | 0.000 |
| 2026-05-12 | 2026-06-05 | -0.080 | 0.000 | 0.000 | -15,591 | 0.000 | 0.000 |
| 2024-02-12 | 2024-03-05 | -0.071 | 57.100 | 0.000 | 0.000 | 67.400 | -2,973 |
