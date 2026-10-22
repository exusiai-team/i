#!/usr/bin/env bash
# 成对交替量全段分钟快照冷建：子进程 vs 本进程，每次用全新缓存目录，用完删掉。在 IB2/ 下运行。
# 用法：bash sellput/explore/coldread/pair_snapall.sh SPY 13:30,15:50 [轮数]
sym=$1; mins=$2; n=${3:-2}
for i in $(seq 1 "$n"); do
  for mode in subproc inproc; do
    d=scripts/_cache/snap_pair_${sym}_${mode}_$i
    rm -rf "$d"
    flag=; [ "$mode" = inproc ] && flag=--inproc
    python -B sellput/explore/coldread/bench_snapall.py "$sym" "$mins" "$d" $flag | grep -v '^  '
    rm -rf "$d"
  done
done
