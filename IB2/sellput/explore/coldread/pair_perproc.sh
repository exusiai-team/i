#!/usr/bin/env bash
# 每个子进程建几个月（SNAP_MONTHS_PER_PROC）对墙钟与子进程峰值：SPY 全段（4 组时刻的并集），每次全新缓存目录、用完删掉。在 IB2/ 下运行。
for k in "$@"; do
  d=scripts/_cache/snap_perproc_$k
  rm -rf "$d"
  echo "== $k/proc"
  python -B sellput/explore/coldread/check_snap.py "$d" "$k" --sym SPY --no-check
  rm -rf "$d"
done
