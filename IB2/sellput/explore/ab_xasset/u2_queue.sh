#!/usr/bin/env bash
# 云端串行跑试错表 U 重测的剩余项：一次一个进程（每个最多 Pool(3)），每项单独日志、以 EXIT_CODE 结尾。
cd "$(dirname "$0")"
run() {
  local log="logs/$1.log"; shift
  echo "== $(date -u +%FT%TZ) $*" > "$log"
  python3 -B "$@" >> "$log" 2>&1
  echo "EXIT_CODE=$?" >> "$log"
  echo "$log $(tail -1 "$log")"
}
run u2_i2_r1_4d u2_i2_r1.py 4d
run u2_i2_r1_4e u2_i2_r1.py 4e
run u2_i2_g_7a u2_i2_g.py 7a
run u2_i2_g_7b u2_i2_g.py 7b
run u2_i2_g_7c u2_i2_g.py 7c
run u2_i1_joint_report u2_i1_joint.py report
run u2_i1_spx_panel u2_i1_spx.py panel
run u2_i1_spx_trades u2_i1_spx.py trades
run u2_i1_spx_acct u2_i1_spx.py acct
run u2_i1_spx_sum u2_i1_spx.py sum
for st in pools run n7 n1scr n4 n23scr; do run "u2_i3_b_$st" u2_i3_b.py "$st"; done
echo QUEUE_DONE
