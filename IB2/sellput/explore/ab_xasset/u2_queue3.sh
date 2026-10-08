#!/usr/bin/env bash
# 串行队列（第一轮 u2_queue.sh 卡在 fork 死锁后的续跑 + 第二轮）：一次一个进程（每个最多 Pool(3)，spawn），每项单独日志、以 EXIT_CODE 结尾。
cd "$(dirname "$0")"
run() {
  local log="logs/q3_$1.log"; shift
  echo "== $(date -u +%FT%TZ) $*" > "$log"
  python3 -B u2_mprun.py "$@" >> "$log" 2>&1
  echo "EXIT_CODE=$?" >> "$log"
  echo "$log $(tail -1 "$log")"
}
run spx_acct u2_i1_spx.py acct
run spx_sum u2_i1_spx.py sum
for st in pools run n7 n1scr n4 n23scr; do run "i3_b_$st" u2_i3_b.py "$st"; done
run r1_4e u2_i2_r1.py 4e
run joint_climb u2_i1_joint.py climb
run joint_report u2_i1_joint.py report
run expiry_models u2_expiry_models.py
for st in 5a 5b 5e 6d; do run "i4_$st" u2_i4.py "$st"; done
for st in prot p5 p5s j3 j1 j1s g6 hold hedge; do run "i4_p_$st" u2_i4_p.py "$st"; done
echo QUEUE3_DONE
