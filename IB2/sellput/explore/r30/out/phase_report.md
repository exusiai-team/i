# R30：周五→周二 put spread 利润时段拆解

这是路径归因，不是新策略回测。阶段金额严格加总到交易表 pnl；阶段内使用 NBBO 中间价解释路径，最后 residual 保留实际平仓/结算/费用。

## 对账与覆盖

### VS15 / IWM

```text
{'trades': 102, 'missing_eod': 0, 'missing_first': 0, 'reconciled': 102, 'pnl_total': 170035.8310791015, 'phase_total': 170035.8310791015, 'max_abs_error': 9.094947017729282e-13}
```

### VS15 / SPY

```text
{'trades': 73, 'missing_eod': 0, 'missing_first': 0, 'reconciled': 73, 'pnl_total': 10170.650000000003, 'phase_total': 10170.65, 'max_abs_error': 1.1368683772161603e-13}
```

### VS15M5XRS3 / IWM

```text
{'trades': 96, 'missing_eod': 0, 'missing_first': 0, 'reconciled': 96, 'pnl_total': 359505.13168945315, 'phase_total': 359505.1316894531, 'max_abs_error': 3.637978807091713e-12}
```

### VS15M5XRS3 / SPY

```text
{'trades': 77, 'missing_eod': 0, 'missing_first': 0, 'reconciled': 77, 'pnl_total': 26021.80000000001, 'phase_total': 26021.8, 'max_abs_error': 0.0}
```

## IS / OOS 阶段汇总

| strategy | flow | sample | phase | rows | amount | mean |
| --- | --- | --- | --- | --- | --- | --- |
| VS15 | IWM | IS | close_residual | 4 | -48276.6 | -12069.15 |
| VS15 | IWM | IS | entry_edge | 61 | 223791.0 | 3668.7049180327867 |
| VS15 | IWM | IS | expiry_day | 57 | -26884.0 | -471.64912280701753 |
| VS15 | IWM | IS | expiry_residual | 57 | -24822.568920898437 | -435.48366527891994 |
| VS15 | IWM | IS | fri_intraday | 61 | -5133.0 | -84.14754098360656 |
| VS15 | IWM | IS | mon_day | 61 | -38768.50000000001 | -635.549180327869 |
| VS15 | IWM | IS | open_fees | 61 | -2853.5 | -46.778688524590166 |
| VS15 | IWM | IS | overnight_gap | 57 | -2476.9999999999986 | -43.45614035087717 |
| VS15 | IWM | IS | weekend_gap | 61 | -2265.4999999999973 | -37.13934426229504 |
| VS15 | IWM | OOS | entry_edge | 41 | 354829.0 | 8654.365853658537 |
| VS15 | IWM | OOS | expiry_day | 41 | -23854.0 | -581.8048780487804 |
| VS15 | IWM | OOS | expiry_residual | 41 | -145400.00000000003 | -3546.3414634146347 |
| VS15 | IWM | OOS | fri_intraday | 41 | 5864.499999999993 | 143.03658536585348 |
| VS15 | IWM | OOS | mon_day | 41 | -43818.0 | -1068.7317073170732 |
| VS15 | IWM | OOS | open_fees | 41 | -3783.0 | -92.26829268292683 |
| VS15 | IWM | OOS | overnight_gap | 41 | -6567.000000000001 | -160.1707317073171 |
| VS15 | IWM | OOS | weekend_gap | 41 | -39546.0 | -964.5365853658536 |
| VS15 | SPY | IS | close_residual | 3 | -5823.4 | -1941.1333333333332 |
| VS15 | SPY | IS | entry_edge | 66 | 36064.0 | 546.4242424242424 |
| VS15 | SPY | IS | expiry_day | 63 | -5246.5 | -83.27777777777777 |
| VS15 | SPY | IS | expiry_residual | 63 | -5892.750000000001 | -93.5357142857143 |
| VS15 | SPY | IS | fri_intraday | 66 | -702.0000000000006 | -10.636363636363646 |
| VS15 | SPY | IS | mon_day | 66 | -5599.5 | -84.8409090909091 |
| VS15 | SPY | IS | open_fees | 66 | -624.0 | -9.454545454545455 |
| VS15 | SPY | IS | overnight_gap | 63 | -19.000000000000057 | -0.3015873015873025 |
| VS15 | SPY | IS | weekend_gap | 66 | -2469.4999999999995 | -37.41666666666666 |
| VS15 | SPY | OOS | entry_edge | 7 | 1008.5 | 144.07142857142858 |
| VS15 | SPY | OOS | expiry_day | 7 | -82.5 | -11.785714285714286 |
| VS15 | SPY | OOS | expiry_residual | 7 | 0.5000000000000213 | 0.07142857142857448 |
| VS15 | SPY | OOS | fri_intraday | 7 | -27.99999999999997 | -3.999999999999996 |
| VS15 | SPY | OOS | mon_day | 7 | -110.0 | -15.714285714285714 |
| VS15 | SPY | OOS | open_fees | 7 | -11.7 | -1.6714285714285713 |
| VS15 | SPY | OOS | overnight_gap | 7 | -17.999999999999996 | -2.5714285714285707 |
| VS15 | SPY | OOS | weekend_gap | 7 | -275.5 | -39.357142857142854 |
| VS15M5XRS3 | IWM | IS | entry_edge | 59 | 339461.0 | 5753.576271186441 |
| VS15M5XRS3 | IWM | IS | expiry_day | 59 | -62105.0 | -1052.6271186440679 |
| VS15M5XRS3 | IWM | IS | expiry_residual | 59 | -48915.76831054687 | -829.0808188228283 |
| VS15M5XRS3 | IWM | IS | fri_intraday | 59 | -9021.5 | -152.90677966101694 |
| VS15M5XRS3 | IWM | IS | mon_day | 59 | -61963.50000000001 | -1050.2288135593221 |
| VS15M5XRS3 | IWM | IS | open_fees | 59 | -4222.400000000001 | -71.56610169491526 |
| VS15M5XRS3 | IWM | IS | overnight_gap | 59 | -518.9999999999977 | -8.796610169491487 |
| VS15M5XRS3 | IWM | IS | weekend_gap | 59 | -9164.499999999996 | -155.33050847457622 |
| VS15M5XRS3 | IWM | OOS | entry_edge | 37 | 691739.5 | 18695.662162162163 |
| VS15M5XRS3 | IWM | OOS | expiry_day | 37 | -59825.0 | -1616.8918918918919 |
| VS15M5XRS3 | IWM | OOS | expiry_residual | 37 | -232112.00000000006 | -6273.297297297298 |
| VS15M5XRS3 | IWM | OOS | fri_intraday | 37 | 21602.000000000004 | 583.8378378378379 |
| VS15M5XRS3 | IWM | OOS | mon_day | 37 | -88144.00000000001 | -2382.270270270271 |
| VS15M5XRS3 | IWM | OOS | open_fees | 37 | -7213.7 | -194.96486486486486 |
| VS15M5XRS3 | IWM | OOS | overnight_gap | 37 | -8143.000000000001 | -220.0810810810811 |
| VS15M5XRS3 | IWM | OOS | weekend_gap | 37 | -101948.0 | -2755.3513513513512 |
| VS15M5XRS3 | SPY | IS | close_residual | 1 | -1987.8 | -1987.8 |
| VS15M5XRS3 | SPY | IS | entry_edge | 68 | 46023.0 | 676.8088235294117 |
| VS15M5XRS3 | SPY | IS | expiry_day | 67 | -7372.0 | -110.02985074626865 |
| VS15M5XRS3 | SPY | IS | expiry_residual | 67 | -6036.350000000001 | -90.09477611940301 |
| VS15M5XRS3 | SPY | IS | fri_intraday | 68 | -961.0000000000006 | -14.132352941176478 |
| VS15M5XRS3 | SPY | IS | mon_day | 68 | -8617.5 | -126.7279411764706 |
| VS15M5XRS3 | SPY | IS | open_fees | 68 | -798.2 | -11.738235294117647 |
| VS15M5XRS3 | SPY | IS | overnight_gap | 67 | -240.0 | -3.582089552238806 |
| VS15M5XRS3 | SPY | IS | weekend_gap | 68 | -3791.9999999999995 | -55.764705882352935 |
| VS15M5XRS3 | SPY | OOS | entry_edge | 9 | 20895.0 | 2321.6666666666665 |
| VS15M5XRS3 | SPY | OOS | expiry_day | 9 | -5019.0 | -557.6666666666666 |
| VS15M5XRS3 | SPY | OOS | expiry_residual | 9 | -11.650000000000144 | -1.2944444444444605 |
| VS15M5XRS3 | SPY | OOS | fri_intraday | 9 | 271.99999999999943 | 30.222222222222157 |
| VS15M5XRS3 | SPY | OOS | mon_day | 9 | -1398.5000000000002 | -155.3888888888889 |
| VS15M5XRS3 | SPY | OOS | open_fees | 9 | -232.7 | -25.855555555555554 |
| VS15M5XRS3 | SPY | OOS | overnight_gap | 9 | -5263.499999999999 | -584.8333333333333 |
| VS15M5XRS3 | SPY | OOS | weekend_gap | 9 | 561.9999999999992 | 62.44444444444436 |

## 年度阶段汇总

| strategy | flow | sample | year | phase | rows | amount | mean |
| --- | --- | --- | --- | --- | --- | --- | --- |
| VS15 | IWM | IS | 2024 | close_residual | 2 | -23594.199999999997 | -11797.099999999999 |
| VS15 | IWM | IS | 2024 | entry_edge | 34 | 97627.0 | 2871.3823529411766 |
| VS15 | IWM | IS | 2024 | expiry_day | 32 | -12232.5 | -382.265625 |
| VS15 | IWM | IS | 2024 | expiry_residual | 32 | -5776.218920898438 | -180.5068412780762 |
| VS15 | IWM | IS | 2024 | fri_intraday | 34 | -5444.999999999998 | -160.14705882352936 |
| VS15 | IWM | IS | 2024 | mon_day | 34 | -12193.500000000004 | -358.6323529411766 |
| VS15 | IWM | IS | 2024 | open_fees | 34 | -1294.8 | -38.08235294117647 |
| VS15 | IWM | IS | 2024 | overnight_gap | 32 | -2414.0 | -75.4375 |
| VS15 | IWM | IS | 2024 | weekend_gap | 34 | -3425.999999999999 | -100.76470588235291 |
| VS15 | IWM | IS | 2025 | close_residual | 2 | -24682.4 | -12341.2 |
| VS15 | IWM | IS | 2025 | entry_edge | 27 | 126164.0 | 4672.740740740741 |
| VS15 | IWM | IS | 2025 | expiry_day | 25 | -14651.5 | -586.06 |
| VS15 | IWM | IS | 2025 | expiry_residual | 25 | -19046.35 | -761.8539999999999 |
| VS15 | IWM | IS | 2025 | fri_intraday | 27 | 311.9999999999983 | 11.555555555555493 |
| VS15 | IWM | IS | 2025 | mon_day | 27 | -26575.000000000004 | -984.2592592592594 |
| VS15 | IWM | IS | 2025 | open_fees | 27 | -1558.7 | -57.729629629629635 |
| VS15 | IWM | IS | 2025 | overnight_gap | 25 | -62.99999999999875 | -2.51999999999995 |
| VS15 | IWM | IS | 2025 | weekend_gap | 27 | 1160.5000000000016 | 42.98148148148154 |
| VS15 | IWM | OOS | 2025 | entry_edge | 12 | 76765.0 | 6397.083333333333 |
| VS15 | IWM | OOS | 2025 | expiry_day | 12 | -9091.999999999998 | -757.6666666666665 |
| VS15 | IWM | OOS | 2025 | expiry_residual | 12 | -37732.84999999999 | -3144.404166666666 |
| VS15 | IWM | OOS | 2025 | fri_intraday | 12 | -3373.0000000000005 | -281.08333333333337 |
| VS15 | IWM | OOS | 2025 | mon_day | 12 | 2459.5000000000023 | 204.9583333333335 |
| VS15 | IWM | OOS | 2025 | open_fees | 12 | -952.9000000000001 | -79.40833333333335 |
| VS15 | IWM | OOS | 2025 | overnight_gap | 12 | 1104.4999999999966 | 92.04166666666639 |
| VS15 | IWM | OOS | 2025 | weekend_gap | 12 | -8128.000000000001 | -677.3333333333334 |
| VS15 | IWM | OOS | 2026 | entry_edge | 29 | 278064.0 | 9588.413793103447 |
| VS15 | IWM | OOS | 2026 | expiry_day | 29 | -14762.000000000002 | -509.03448275862075 |
| VS15 | IWM | OOS | 2026 | expiry_residual | 29 | -107667.15000000002 | -3712.660344827587 |
| VS15 | IWM | OOS | 2026 | fri_intraday | 29 | 9237.499999999993 | 318.5344827586204 |
| VS15 | IWM | OOS | 2026 | mon_day | 29 | -46277.50000000001 | -1595.7758620689658 |
| VS15 | IWM | OOS | 2026 | open_fees | 29 | -2830.1 | -97.58965517241379 |
| VS15 | IWM | OOS | 2026 | overnight_gap | 29 | -7671.499999999997 | -264.5344827586206 |
| VS15 | IWM | OOS | 2026 | weekend_gap | 29 | -31417.999999999996 | -1083.3793103448274 |
| VS15 | SPY | IS | 2022 | close_residual | 2 | -3393.0 | -1696.5 |
| VS15 | SPY | IS | 2022 | entry_edge | 5 | 2661.0 | 532.2 |
| VS15 | SPY | IS | 2022 | expiry_day | 3 | -541.5 | -180.5 |
| VS15 | SPY | IS | 2022 | expiry_residual | 3 | 0.0 | 0.0 |
| VS15 | SPY | IS | 2022 | fri_intraday | 5 | 219.0 | 43.8 |
| VS15 | SPY | IS | 2022 | mon_day | 5 | 895.0000000000001 | 179.00000000000003 |
| VS15 | SPY | IS | 2022 | open_fees | 5 | -36.4 | -7.279999999999999 |
| VS15 | SPY | IS | 2022 | overnight_gap | 3 | -234.99999999999997 | -78.33333333333333 |
| VS15 | SPY | IS | 2022 | weekend_gap | 5 | -7.500000000000114 | -1.5000000000000226 |
| VS15 | SPY | IS | 2023 | close_residual | 1 | -2430.4 | -2430.4 |
| VS15 | SPY | IS | 2023 | entry_edge | 43 | 24470.5 | 569.0813953488372 |
| VS15 | SPY | IS | 2023 | expiry_day | 42 | -2556.0 | -60.857142857142854 |
| VS15 | SPY | IS | 2023 | expiry_residual | 42 | -763.9000000000005 | -18.18809523809525 |
| VS15 | SPY | IS | 2023 | fri_intraday | 43 | -1004.0000000000005 | -23.348837209302335 |
| VS15 | SPY | IS | 2023 | mon_day | 43 | -6114.000000000001 | -142.18604651162792 |
| VS15 | SPY | IS | 2023 | open_fees | 43 | -430.3 | -10.006976744186046 |
| VS15 | SPY | IS | 2023 | overnight_gap | 42 | -379.5 | -9.035714285714286 |
| VS15 | SPY | IS | 2023 | weekend_gap | 43 | -1178.9999999999995 | -27.41860465116278 |
| VS15 | SPY | IS | 2024 | entry_edge | 14 | 7866.0 | 561.8571428571429 |
| VS15 | SPY | IS | 2024 | expiry_day | 14 | -1388.5 | -99.17857142857143 |
| VS15 | SPY | IS | 2024 | expiry_residual | 14 | -4474.55 | -319.6107142857143 |
| VS15 | SPY | IS | 2024 | fri_intraday | 14 | 159.49999999999983 | 11.39285714285713 |
| VS15 | SPY | IS | 2024 | mon_day | 14 | -294.9999999999998 | -21.071428571428555 |
| VS15 | SPY | IS | 2024 | open_fees | 14 | -145.6 | -10.4 |
| VS15 | SPY | IS | 2024 | overnight_gap | 14 | 35.99999999999994 | 2.571428571428567 |
| VS15 | SPY | IS | 2024 | weekend_gap | 14 | -1332.5000000000002 | -95.17857142857144 |
| VS15 | SPY | IS | 2025 | entry_edge | 4 | 1066.5 | 266.625 |
| VS15 | SPY | IS | 2025 | expiry_day | 4 | -760.5000000000001 | -190.12500000000003 |
| VS15 | SPY | IS | 2025 | expiry_residual | 4 | -654.3 | -163.575 |
| VS15 | SPY | IS | 2025 | fri_intraday | 4 | -76.50000000000003 | -19.125000000000007 |
| VS15 | SPY | IS | 2025 | mon_day | 4 | -85.5 | -21.375 |
| VS15 | SPY | IS | 2025 | open_fees | 4 | -11.700000000000001 | -2.9250000000000003 |
| VS15 | SPY | IS | 2025 | overnight_gap | 4 | 559.5 | 139.875 |
| VS15 | SPY | IS | 2025 | weekend_gap | 4 | 49.50000000000003 | 12.375000000000007 |
| VS15 | SPY | OOS | 2025 | entry_edge | 1 | 93.5 | 93.5 |
| VS15 | SPY | OOS | 2025 | expiry_day | 1 | -1.0000000000000002 | -1.0000000000000002 |
| VS15 | SPY | OOS | 2025 | expiry_residual | 1 | 0.0 | 0.0 |
| VS15 | SPY | OOS | 2025 | fri_intraday | 1 | 7.500000000000007 | 7.500000000000007 |
| VS15 | SPY | OOS | 2025 | mon_day | 1 | -6.000000000000003 | -6.000000000000003 |
| VS15 | SPY | OOS | 2025 | open_fees | 1 | -1.3 | -1.3 |
| VS15 | SPY | OOS | 2025 | overnight_gap | 1 | -1.9999999999999998 | -1.9999999999999998 |
| VS15 | SPY | OOS | 2025 | weekend_gap | 1 | -46.0 | -46.0 |
| VS15 | SPY | OOS | 2026 | entry_edge | 6 | 915.0 | 152.5 |
| VS15 | SPY | OOS | 2026 | expiry_day | 6 | -81.5 | -13.583333333333334 |
| VS15 | SPY | OOS | 2026 | expiry_residual | 6 | 0.5000000000000213 | 0.08333333333333688 |
| VS15 | SPY | OOS | 2026 | fri_intraday | 6 | -35.49999999999998 | -5.916666666666663 |
| VS15 | SPY | OOS | 2026 | mon_day | 6 | -104.0 | -17.333333333333332 |
| VS15 | SPY | OOS | 2026 | open_fees | 6 | -10.4 | -1.7333333333333334 |
| VS15 | SPY | OOS | 2026 | overnight_gap | 6 | -15.999999999999996 | -2.666666666666666 |
| VS15 | SPY | OOS | 2026 | weekend_gap | 6 | -229.5 | -38.25 |
| VS15M5XRS3 | IWM | IS | 2024 | entry_edge | 32 | 112812.0 | 3525.375 |
| VS15M5XRS3 | IWM | IS | 2024 | expiry_day | 32 | -23046.0 | -720.1875 |
| VS15M5XRS3 | IWM | IS | 2024 | expiry_residual | 32 | -7807.368310546872 | -243.98025970458974 |
| VS15M5XRS3 | IWM | IS | 2024 | fri_intraday | 32 | -6468.999999999998 | -202.15624999999994 |
| VS15M5XRS3 | IWM | IS | 2024 | mon_day | 32 | -18627.500000000004 | -582.1093750000001 |
| VS15M5XRS3 | IWM | IS | 2024 | open_fees | 32 | -1467.7 | -45.865625 |
| VS15M5XRS3 | IWM | IS | 2024 | overnight_gap | 32 | -1074.999999999999 | -33.59374999999997 |
| VS15M5XRS3 | IWM | IS | 2024 | weekend_gap | 32 | -4974.999999999998 | -155.46874999999994 |
| VS15M5XRS3 | IWM | IS | 2025 | entry_edge | 27 | 226649.0 | 8394.407407407407 |
| VS15M5XRS3 | IWM | IS | 2025 | expiry_day | 27 | -39059.0 | -1446.6296296296296 |
| VS15M5XRS3 | IWM | IS | 2025 | expiry_residual | 27 | -41108.399999999994 | -1522.533333333333 |
| VS15M5XRS3 | IWM | IS | 2025 | fri_intraday | 27 | -2552.5000000000023 | -94.53703703703712 |
| VS15M5XRS3 | IWM | IS | 2025 | mon_day | 27 | -43336.00000000001 | -1605.0370370370374 |
| VS15M5XRS3 | IWM | IS | 2025 | open_fees | 27 | -2754.7000000000003 | -102.02592592592593 |
| VS15M5XRS3 | IWM | IS | 2025 | overnight_gap | 27 | 556.0000000000014 | 20.59259259259264 |
| VS15M5XRS3 | IWM | IS | 2025 | weekend_gap | 27 | -4189.499999999998 | -155.1666666666666 |
| VS15M5XRS3 | IWM | OOS | 2025 | entry_edge | 11 | 136552.5 | 12413.863636363636 |
| VS15M5XRS3 | IWM | OOS | 2025 | expiry_day | 11 | -24751.499999999996 | -2250.1363636363635 |
| VS15M5XRS3 | IWM | OOS | 2025 | expiry_residual | 11 | -60491.25 | -5499.204545454545 |
| VS15M5XRS3 | IWM | OOS | 2025 | fri_intraday | 11 | -5631.499999999997 | -511.9545454545452 |
| VS15M5XRS3 | IWM | OOS | 2025 | mon_day | 11 | 10578.0 | 961.6363636363636 |
| VS15M5XRS3 | IWM | OOS | 2025 | open_fees | 11 | -1670.5 | -151.86363636363637 |
| VS15M5XRS3 | IWM | OOS | 2025 | overnight_gap | 11 | 11242.999999999995 | 1022.0909090909086 |
| VS15M5XRS3 | IWM | OOS | 2025 | weekend_gap | 11 | -27852.0 | -2532.0 |
| VS15M5XRS3 | IWM | OOS | 2026 | entry_edge | 26 | 555187.0 | 21353.346153846152 |
| VS15M5XRS3 | IWM | OOS | 2026 | expiry_day | 26 | -35073.5 | -1348.9807692307693 |
| VS15M5XRS3 | IWM | OOS | 2026 | expiry_residual | 26 | -171620.75000000006 | -6600.798076923079 |
| VS15M5XRS3 | IWM | OOS | 2026 | fri_intraday | 26 | 27233.5 | 1047.4423076923076 |
| VS15M5XRS3 | IWM | OOS | 2026 | mon_day | 26 | -98722.00000000001 | -3797.0000000000005 |
| VS15M5XRS3 | IWM | OOS | 2026 | open_fees | 26 | -5543.2 | -213.2 |
| VS15M5XRS3 | IWM | OOS | 2026 | overnight_gap | 26 | -19385.999999999993 | -745.6153846153843 |
| VS15M5XRS3 | IWM | OOS | 2026 | weekend_gap | 26 | -74096.0 | -2849.846153846154 |
| VS15M5XRS3 | SPY | IS | 2022 | close_residual | 1 | -1987.8 | -1987.8 |
| VS15M5XRS3 | SPY | IS | 2022 | entry_edge | 4 | 2837.5 | 709.375 |
| VS15M5XRS3 | SPY | IS | 2022 | expiry_day | 3 | -694.5 | -231.5 |
| VS15M5XRS3 | SPY | IS | 2022 | expiry_residual | 3 | -1.1368683772161603e-13 | -3.789561257387201e-14 |
| VS15M5XRS3 | SPY | IS | 2022 | fri_intraday | 4 | 273.0 | 68.25 |
| VS15M5XRS3 | SPY | IS | 2022 | mon_day | 4 | 568.0000000000001 | 142.00000000000003 |
| VS15M5XRS3 | SPY | IS | 2022 | open_fees | 4 | -36.400000000000006 | -9.100000000000001 |
| VS15M5XRS3 | SPY | IS | 2022 | overnight_gap | 3 | -270.49999999999994 | -90.16666666666664 |
| VS15M5XRS3 | SPY | IS | 2022 | weekend_gap | 4 | -328.50000000000017 | -82.12500000000004 |
| VS15M5XRS3 | SPY | IS | 2023 | entry_edge | 43 | 32334.5 | 751.9651162790698 |
| VS15M5XRS3 | SPY | IS | 2023 | expiry_day | 43 | -4254.0 | -98.93023255813954 |
| VS15M5XRS3 | SPY | IS | 2023 | expiry_residual | 43 | -920.5000000000013 | -21.406976744186075 |
| VS15M5XRS3 | SPY | IS | 2023 | fri_intraday | 43 | -1298.5000000000005 | -30.197674418604663 |
| VS15M5XRS3 | SPY | IS | 2023 | mon_day | 43 | -8318.5 | -193.45348837209303 |
| VS15M5XRS3 | SPY | IS | 2023 | open_fees | 43 | -562.9 | -13.090697674418605 |
| VS15M5XRS3 | SPY | IS | 2023 | overnight_gap | 43 | -712.4999999999999 | -16.569767441860463 |
| VS15M5XRS3 | SPY | IS | 2023 | weekend_gap | 43 | -1794.9999999999993 | -41.744186046511615 |
| VS15M5XRS3 | SPY | IS | 2024 | entry_edge | 18 | 10433.5 | 579.6388888888889 |
| VS15M5XRS3 | SPY | IS | 2024 | expiry_day | 18 | -2405.5 | -133.63888888888889 |
| VS15M5XRS3 | SPY | IS | 2024 | expiry_residual | 18 | -5115.85 | -284.2138888888889 |
| VS15M5XRS3 | SPY | IS | 2024 | fri_intraday | 18 | 79.49999999999987 | 4.41666666666666 |
| VS15M5XRS3 | SPY | IS | 2024 | mon_day | 18 | -695.9999999999999 | -38.66666666666666 |
| VS15M5XRS3 | SPY | IS | 2024 | open_fees | 18 | -193.70000000000002 | -10.761111111111113 |
| VS15M5XRS3 | SPY | IS | 2024 | overnight_gap | 18 | 760.0 | 42.22222222222222 |
| VS15M5XRS3 | SPY | IS | 2024 | weekend_gap | 18 | -1673.0000000000002 | -92.94444444444446 |
| VS15M5XRS3 | SPY | IS | 2025 | entry_edge | 3 | 417.5 | 139.16666666666666 |
| VS15M5XRS3 | SPY | IS | 2025 | expiry_day | 3 | -18.0 | -6.0 |
| VS15M5XRS3 | SPY | IS | 2025 | expiry_residual | 3 | 4.973799150320701e-14 | 1.6579330501069005e-14 |
| VS15M5XRS3 | SPY | IS | 2025 | fri_intraday | 3 | -15.000000000000004 | -5.000000000000001 |
| VS15M5XRS3 | SPY | IS | 2025 | mon_day | 3 | -171.00000000000003 | -57.00000000000001 |
| VS15M5XRS3 | SPY | IS | 2025 | open_fees | 3 | -5.2 | -1.7333333333333334 |
| VS15M5XRS3 | SPY | IS | 2025 | overnight_gap | 3 | -17.000000000000004 | -5.666666666666668 |
| VS15M5XRS3 | SPY | IS | 2025 | weekend_gap | 3 | 4.5000000000000036 | 1.500000000000001 |
| VS15M5XRS3 | SPY | OOS | 2025 | entry_edge | 4 | 4660.000000000001 | 1165.0000000000002 |
| VS15M5XRS3 | SPY | OOS | 2025 | expiry_day | 4 | -856.0000000000001 | -214.00000000000003 |
| VS15M5XRS3 | SPY | OOS | 2025 | expiry_residual | 4 | -11.649999999999093 | -2.912499999999773 |
| VS15M5XRS3 | SPY | OOS | 2025 | fri_intraday | 4 | 28.999999999999996 | 7.249999999999999 |
| VS15M5XRS3 | SPY | OOS | 2025 | mon_day | 4 | -2830.4999999999995 | -707.6249999999999 |
| VS15M5XRS3 | SPY | OOS | 2025 | open_fees | 4 | -65.0 | -16.25 |
| VS15M5XRS3 | SPY | OOS | 2025 | overnight_gap | 4 | -1599.0 | -399.75 |
| VS15M5XRS3 | SPY | OOS | 2025 | weekend_gap | 4 | 2888.499999999999 | 722.1249999999998 |
| VS15M5XRS3 | SPY | OOS | 2026 | entry_edge | 5 | 16235.0 | 3247.0 |
| VS15M5XRS3 | SPY | OOS | 2026 | expiry_day | 5 | -4163.0 | -832.6 |
| VS15M5XRS3 | SPY | OOS | 2026 | expiry_residual | 5 | -1.0516032489249483e-12 | -2.1032064978498967e-13 |
| VS15M5XRS3 | SPY | OOS | 2026 | fri_intraday | 5 | 242.99999999999943 | 48.59999999999989 |
| VS15M5XRS3 | SPY | OOS | 2026 | mon_day | 5 | 1431.9999999999993 | 286.39999999999986 |
| VS15M5XRS3 | SPY | OOS | 2026 | open_fees | 5 | -167.7 | -33.54 |
| VS15M5XRS3 | SPY | OOS | 2026 | overnight_gap | 5 | -3664.4999999999986 | -732.8999999999997 |
| VS15M5XRS3 | SPY | OOS | 2026 | weekend_gap | 5 | -2326.5 | -465.3 |
