#!/bin/bash
# 第二批（修结构打分的资金效率缺陷），4 个变体跑之前定好
cd /home/user/i/IB2/sellput/explore/ab_xasset
for v in eff wide+eff eff+stop2 wide+eff+stop2; do
  U_VARIANT=$v THETADATA_TIER=value /home/user/venv/bin/python -B u_long_select.py r3 > logs/u_long_select_r3_$v.log 2>&1
  echo "EXIT_CODE=$?" >> logs/u_long_select_r3_$v.log
  echo "$v done $(date +%T)" >> logs/run_refine.log
done
echo ALL3_DONE >> logs/run_refine.log
