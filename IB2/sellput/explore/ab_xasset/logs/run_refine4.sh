#!/bin/bash
# 第三批（eff 在同跌 3% 时就用满尾部预算 → 分级尾部上限），3 个变体跑之前定好
cd /home/user/i/IB2/sellput/explore/ab_xasset
for v in grade eff+grade wide+eff+stop2+grade; do
  U_VARIANT=$v THETADATA_TIER=value /home/user/venv/bin/python -B u_long_select.py r3 > logs/u_long_select_r3_$v.log 2>&1
  echo "EXIT_CODE=$?" >> logs/u_long_select_r3_$v.log
  echo "$v done $(date +%T)" >> logs/run_refine.log
done
echo ALL4_DONE >> logs/run_refine.log
