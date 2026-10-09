#!/bin/bash
cd /home/user/i/IB2/sellput/explore/ab_xasset
for v in stop1.5 stop3 top2+stop2; do
  U_VARIANT=$v THETADATA_TIER=value /home/user/venv/bin/python -B u_long_select.py r3 > logs/u_long_select_r3_$v.log 2>&1
  echo "EXIT_CODE=$?" >> logs/u_long_select_r3_$v.log
  echo "$v done $(date +%T)" >> logs/run_refine.log
done
echo ALL2_DONE >> logs/run_refine.log
