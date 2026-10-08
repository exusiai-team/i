"""口径 U 下原样重跑 soxl_timing/s0x 脚本（不改原脚本）。
问题：s03/s04/s06/s07/s08/s09/s10/s11 的结论在 U 下还成立吗。
方法：u2_patch.run_script 打补丁后 runpy 跑原 __main__；面板层（s03/s04/s07/s08/s11 §1/2/4）用 points_u，账户层（s06/s09/s10/s11 §3）用 apply_u。
用法（在 soxl_timing 下）：PYTHONUTF8=1 ../../../.venv/Scripts/python.exe -B u2_wrap.py s10 [old]
输出：u2_<name>.txt（stdout）、u2_<name>.parquet（原脚本写的 parquet，加前缀不覆盖）；old 参数 → u2old_ 前缀（旧口径对照）。
"""
import sys
from u2_patch import run_script

if __name__ == "__main__":
    name = sys.argv[1]
    print(run_script(name, u=not (len(sys.argv) > 2 and sys.argv[2] == "old")))
