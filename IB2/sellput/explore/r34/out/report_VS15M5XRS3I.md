# R34：VS15M5XRS3I 盈亏拆解

## 1. 按流 × 段

| tag | sample | n | pnl | win | worst | sum_pct | worst_pct |
|---|---|---|---|---|---|---|---|
| iwm_fri2_d25_w2 | IS | 59 | 141,354 | 0.966 | -2,610 | 1.448 | -0.025 |
| iwm_fri2_d25_w2 | OOS | 37 | 212,692 | 0.865 | -23,440 | 0.712 | -0.063 |
| iwm_mon1_d25_w8 | IS | 30 | 6,887 | 0.800 | -513 | 0.061 | -0.005 |
| iwm_mon1_d25_w8 | OOS | 22 | 7,560 | 0.636 | -8,057 | 0.035 | -0.020 |
| iwm_mon2_d10_w8 | IS | 96 | 1,872 | 0.938 | -552 | 0.037 | -0.022 |
| iwm_mon2_d10_w8 | OOS | 12 | -210 | 0.917 | -1,623 | 0.000 | -0.004 |
| spy_fri2_d15_w2 | IS | 67 | 15,943 | 0.940 | -1,900 | 0.471 | -0.045 |
| spy_fri2_d15_w2 | OOS | 8 | 9,577 | 1.000 | 29.700 | 0.033 | 0.000 |
| spy_fri5_d20_w8 | IS | 40 | 1,624 | 0.950 | -643 | 0.031 | -0.015 |
| spy_fri5_d20_w8 | OOS | 12 | 3,852 | 0.917 | -140 | 0.013 | -0.000 |

## 按流 × 年（单笔损益 / 前一日权益 之和）

| tag | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|
| iwm_fri2_d25_w2 | 0.000 | 0.000 | 0.000 | 0.774 | 0.850 | 0.537 |
| iwm_mon1_d25_w8 | 0.000 | 0.000 | 0.000 | 0.010 | 0.067 | 0.018 |
| iwm_mon2_d10_w8 | -0.016 | 0.018 | 0.016 | 0.013 | 0.006 | -0.001 |
| spy_fri2_d15_w2 | 0.000 | 0.015 | 0.436 | 0.019 | 0.011 | 0.024 |
| spy_fri5_d20_w8 | 0.007 | 0.000 | 0.024 | -0.005 | 0.009 | 0.010 |

## 出场方式

| tag | exit | n | pnl |
|---|---|---|---|
| iwm_fri2_d25_w2 | buyback+expiry | 16 | -48,756 |
| iwm_fri2_d25_w2 | expiry | 80 | 402,803 |
| iwm_mon1_d25_w8 | buyback+expiry | 21 | -10,860 |
| iwm_mon1_d25_w8 | expiry | 31 | 25,307 |
| iwm_mon2_d10_w8 | buyback+expiry | 9 | -3,439 |
| iwm_mon2_d10_w8 | expiry | 99 | 5,102 |
| spy_fri2_d15_w2 | buyback+expiry | 6 | -3,050 |
| spy_fri2_d15_w2 | expiry | 68 | 29,377 |
| spy_fri2_d15_w2 | stop | 1 | -808 |
| spy_fri5_d20_w8 | buyback+expiry | 3 | -1,105 |
| spy_fri5_d20_w8 | expiry | 3 | 1,278 |
| spy_fri5_d20_w8 | tp | 46 | 5,303 |

## 2. 按流 × 持有时段（美元；fri_intraday = 开仓到开仓日收盘，mon_day = 中间持有日盘中）

| tag | sample | overnight_gap | fri_intraday | expiry_day | open_fees | expiry_residual | close_residual | mon_day | entry_edge | weekend_gap |
|---|---|---|---|---|---|---|---|---|---|---|
| iwm_fri2_d25_w2 | IS | 538 | 8,848 | 61,047 | -4,160 | 9,531 | 0.000 | 60,926 | -4,584 | 9,207 |
| iwm_fri2_d25_w2 | OOS | 7,961 | -21,235 | 58,828 | -7,106 | -1,543 | 0.000 | 86,902 | -11,518 | 100,404 |
| iwm_mon1_d25_w8 | IS | 1,500 | 304 | 5,808 | -255 | -246 | 0.000 | 0.000 | -224 | 0.000 |
| iwm_mon1_d25_w8 | OOS | -13,837 | 5,935 | 17,361 | -715 | -542 | 0.000 | 0.000 | -643 | 0.000 |
| iwm_mon2_d10_w8 | IS | 650 | 636 | 999 | -286 | -240 | 0.000 | 393 | -279 | 0.000 |
| iwm_mon2_d10_w8 | OOS | -1,729 | 252 | 986 | -85.800 | -838 | 0.000 | 1,284 | -80.000 | 0.000 |
| spy_fri2_d15_w2 | IS | 208 | 940 | 7,357 | -789 | -3,245 | -19.800 | 8,460 | -667 | 3,700 |
| spy_fri2_d15_w2 | OOS | 5,205 | -267 | 4,998 | -228 | -9.650 | 0.000 | 1,356 | -788 | -689 |
| spy_fri5_d20_w8 | IS | -189 | 28.500 | 342 | -55.900 | -71.800 | -95.000 | 1,212 | -112 | 566 |
| spy_fri5_d20_w8 | OOS | 2,648 | -82.500 | 1,155 | -57.200 | 419 | -87.400 | 245 | -250 | -139 |

## 3. 定仓卡在哪一道（走到定仓的开仓次数；mean_frac = 最后张数 / 比例张数）

| stream | bind | n | mean_frac |
|---|---|---|---|
| iwm_fri2_d25_w2 | ratio | 1 | 1.000 |
| iwm_fri2_d25_w2 | tail | 101 | 0.475 |
| iwm_mon1_d25_w8 | ratio | 9 | 1.000 |
| iwm_mon1_d25_w8 | tail | 104 | 0.083 |
| iwm_mon2_d10_w8 | ratio | 48 | 1.000 |
| iwm_mon2_d10_w8 | tail | 131 | 0.113 |
| spy_fri2_d15_w2 | ratio | 6 | 1.000 |
| spy_fri2_d15_w2 | tail | 156 | 0.264 |
| spy_fri5_d20_w8 | ratio | 45 | 1.000 |
| spy_fri5_d20_w8 | tail | 51 | 0.135 |

## 4. 最大亏损 20 笔（pct = 损益 / 平仓前一日权益）

| opened | closed | tag | qty | q_ratio | q_tail | bind | open_net | pnl | pct | exit | path |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-05-15 13:38:00 | 2026-05-19 16:00:00 | iwm_fri2_d25_w2 | 179 | 449 | 179 | tail | -0.710 | -23,440 | -0.063 | buyback+expiry | entry_edge:-537; fri_intraday:-6981; open_fees:-233; weekend_gap:+10740; mon_day:-5459; overnight_gap:-24702; expiry_day:+6355; expiry_residual:-2622 |
| 2024-02-09 15:50:00 | 2024-02-13 16:00:00 | spy_fri2_d15_w2 | 10 | 16 | 10 | tail | -0.300 | -1,900 | -0.045 | buyback+expiry | weekend_gap:+50; overnight_gap:-1515; expiry_day:+675; expiry_residual:-1167 |
| 2026-08-14 13:31:00 | 2026-08-18 16:00:00 | iwm_fri2_d25_w2 | 172 | 394 | 172 | tail | -0.400 | -19,255 | -0.043 | buyback+expiry | entry_edge:-344; fri_intraday:+1118; open_fees:-224; weekend_gap:-1290; mon_day:+3268; overnight_gap:-4386; expiry_day:-24080; expiry_residual:+6682 |
| 2026-09-11 13:31:00 | 2026-09-15 16:00:00 | iwm_fri2_d25_w2 | 207 | 565 | 207 | tail | -0.440 | -15,929 | -0.037 | buyback+expiry | entry_edge:-517; fri_intraday:-2277; open_fees:-269; weekend_gap:-5485; mon_day:+6107; overnight_gap:+621; expiry_day:-4761; expiry_residual:-9346 |
| 2024-03-01 15:50:00 | 2024-03-05 16:00:00 | spy_fri2_d15_w2 | 9 | 12 | 9 | tail | -0.240 | -1,350 | -0.033 | buyback+expiry | mon_day:+117; overnight_gap:-81; expiry_day:-176; expiry_residual:-1198 |
| 2022-12-02 15:50:00 | 2022-12-05 16:00:00 | spy_fri2_d15_w2 | 6 | 6 | 8 | ratio | -0.340 | -808 | -0.032 | stop | weekend_gap:-135; mon_day:-672 |
| 2025-12-26 13:30:00 | 2025-12-30 16:00:00 | iwm_fri2_d25_w2 | 111 | 313 | 111 | tail | -0.390 | -6,432 | -0.026 | buyback+expiry | entry_edge:-167; fri_intraday:+1443; open_fees:-144; weekend_gap:-1887; mon_day:+555; overnight_gap:+1055; expiry_day:-6049; expiry_residual:-1238 |
| 2025-02-28 13:30:00 | 2025-03-04 16:00:00 | iwm_fri2_d25_w2 | 67 | 145 | 67 | tail | -0.540 | -2,610 | -0.025 | buyback+expiry | entry_edge:-67; fri_intraday:+2144; open_fees:-87; weekend_gap:+737; mon_day:-5058; overnight_gap:-9782; expiry_day:+11491; expiry_residual:-1987 |
| 2021-10-25 13:30:00 | 2021-10-27 16:00:00 | iwm_mon2_d10_w8 | 3 | 3 | 6 | ratio | -0.160 | -552 | -0.022 | buyback+expiry | expiry_day:-578; expiry_residual:+84 |
| 2026-07-06 13:30:00 | 2026-07-07 16:00:00 | iwm_mon1_d25_w8 | 62 | 62 | 74 | ratio | -0.420 | -8,057 | -0.020 | buyback+expiry | entry_edge:-93; fri_intraday:-403; open_fees:-81; overnight_gap:+434; expiry_day:-8804; expiry_residual:+890 |
| 2025-12-12 13:30:00 | 2025-12-16 16:00:00 | iwm_fri2_d25_w2 | 120 | 213 | 120 | tail | -0.590 | -3,834 | -0.016 | buyback+expiry | entry_edge:-180; fri_intraday:-2880; open_fees:-156; weekend_gap:+4320; mon_day:-7380; overnight_gap:+2040; expiry_day:+120; expiry_residual:+282 |
| 2024-04-12 15:51:00 | 2024-04-19 16:00:00 | spy_fri5_d20_w8 | 1 | 1 | 4 | ratio | -1.340 | -643 | -0.015 | buyback+expiry | weekend_gap:+78; mon_day:-228; overnight_gap:+87; mon_day:-145; overnight_gap:+90; mon_day:-66; expiry_day:-312; expiry_residual:-165 |
| 2021-11-29 13:30:00 | 2021-12-01 16:00:00 | iwm_mon2_d10_w8 | 3 | 3 | 7 | ratio | -0.310 | -294 | -0.012 | buyback+expiry | overnight_gap:-56; overnight_gap:+188; expiry_day:-398 |
| 2022-01-03 13:30:00 | 2022-01-05 16:00:00 | iwm_mon2_d10_w8 | 2 | 2 | 6 | ratio | -0.210 | -288 | -0.012 | buyback+expiry | expiry_day:-301 |
| 2022-04-04 13:31:00 | 2022-04-06 16:00:00 | iwm_mon2_d10_w8 | 2 | 2 | 7 | ratio | -0.200 | -252 | -0.010 | buyback+expiry | mon_day:-131; overnight_gap:-96; expiry_day:-148; expiry_residual:+100 |
| 2022-09-12 13:30:00 | 2022-09-14 16:00:00 | iwm_mon2_d10_w8 | 3 | 3 | 7 | ratio | -0.260 | -216 | -0.009 | buyback+expiry | overnight_gap:-206; mon_day:-268; overnight_gap:+118; expiry_day:+393; expiry_residual:-252 |
| 2023-04-24 13:30:00 | 2023-04-26 16:00:00 | iwm_mon2_d10_w8 | 1 | 7 | 1 | tail | -0.120 | -216 | -0.007 | buyback+expiry | mon_day:-75; expiry_day:-92 |
| 2026-08-31 13:30:00 | 2026-09-01 16:00:00 | iwm_mon1_d25_w8 | 81 | 106 | 81 | tail | -0.340 | -2,669 | -0.006 | buyback+expiry | entry_edge:-81; fri_intraday:+1822; open_fees:-105; overnight_gap:-1822; expiry_day:-1094; expiry_residual:-1389 |
| 2025-01-06 13:30:00 | 2025-01-07 16:00:00 | iwm_mon1_d25_w8 | 3 | 20 | 3 | tail | -0.290 | -513 | -0.005 | buyback+expiry | fri_intraday:-96; overnight_gap:+105; expiry_day:-256; expiry_residual:-258 |
| 2024-04-29 13:30:00 | 2024-04-30 16:00:00 | iwm_mon1_d25_w8 | 1 | 12 | 1 | tail | -0.370 | -214 | -0.005 | buyback+expiry | overnight_gap:-112; expiry_day:-183; expiry_residual:+90 |

## 5. 前 5 个回撤段（段内平仓的各流损益）

| peak | trough | dd | iwm_fri2_d25_w2 | iwm_mon1_d25_w8 | spy_fri5_d20_w8 | spy_fri2_d15_w2 | iwm_mon2_d10_w8 |
|---|---|---|---|---|---|---|---|
| 2024-07-30 | 2024-08-05 | -0.082 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 2026-05-12 | 2026-06-05 | -0.080 | -13,260 | 0.000 | 0.000 | 0.000 | 0.000 |
| 2026-08-17 | 2026-09-15 | -0.072 | -27,493 | -2,669 | 73.800 | 0.000 | 0.000 |
| 2024-02-12 | 2024-03-05 | -0.071 | 0.000 | 0.000 | 67.400 | -2,973 | 57.100 |
| 2025-01-28 | 2025-02-03 | -0.066 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
