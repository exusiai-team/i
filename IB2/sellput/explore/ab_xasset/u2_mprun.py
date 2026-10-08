"""用 spawn 方式跑 u2_* 脚本：fork 出来的 Pool 子进程继承了 polars 线程池的状态，第一次并行 polars 调用就会卡死（u2_i1_spx acct 实测）。
用法：python -B u2_mprun.py <脚本.py> [参数...]，与直接运行脚本等价，只是 multiprocessing 改用 spawn。"""
import multiprocessing as mp
import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    mp.set_start_method("spawn")
    script = str(Path(sys.argv[1]).resolve())
    sys.argv = [script, *sys.argv[2:]]
    sys.path[0] = str(Path(script).parent)
    runpy.run_path(script, run_name="__main__")
