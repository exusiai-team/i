import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "r1_robust"))
t=time.time()
from lib import *
print("import", time.time()-t)
d,w=tier_defs("B4"); print(w)
for i in range(3):
    t=time.time(); eq,_,_=b4(0.5,25000); print("run",time.time()-t)
t=time.time(); eq,_,_=b4(0.5,1_000_000); print("run1M",time.time()-t)
print(fmt(metrics(eq)))
