#!/usr/bin/env bash
# 第三轮串行队列（接在 u2_queue3.sh 之后）：SPX 30 天面板接线修复后的账户层重跑、VIX call 价差。
cd "$(dirname "$0")"
run() {
  local log="logs/q4_$1.log"; shift
  echo "== $(date -u +%FT%TZ) $*" > "$log"
  python3 -B u2_mprun.py "$@" >> "$log" 2>&1
  echo "EXIT_CODE=$?" >> "$log"
  echo "$log $(tail -1 "$log")"
}
run spx_acct u2_i1_spx.py acct
run spx_sum u2_i1_spx.py sum
run vix u2_vix.py
echo QUEUE4_DONE
