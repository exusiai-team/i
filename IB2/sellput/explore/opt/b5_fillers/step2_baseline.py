import numpy as np, time
import lib, strategy
from lib import *
env = Env5()
t=time.time()
exp = {("readme",0.5,25000):(271.9,-17.16),("readme",0.5,100000):(273.2,-16.78),("readme",0.5,1000000):(271.7,-16.76)}
for c,(a,b) in exp.items():
    eq,done,cut = env.run5(*c, add=[("iwm_fri2",0.10)])
    m = env.metrics(eq)
    print(c, round(m["cagr"]*100,1), round(m["dd"]*100,2), "expected", a, b, "cuts", cut, "n_fri2", sum(1 for t_,u in done if t_.info["stream"]=="iwm_fri2"), round(time.time()-t))
# compare to official tier B4 trade list
env.off.tier = strategy.TIERS["B4"]
env.off._streams_cache.pop(0.5, None)
off = env.off.flatten(env.off.load_streams(0.5))
mine = env.b3("patched",0.5)  # unused
