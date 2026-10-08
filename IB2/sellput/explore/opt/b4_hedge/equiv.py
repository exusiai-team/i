import numpy as np, hedge as H, strategy as S, tail, select_k as SK
env = H.HEnv(); mx = 0
for cap in (25_000, 100_000, 1_000_000):
    for slip in (0.5, 1.0):
        a = env.run("readme", slip, cap, 1.14, S.TAIL_CAP["B3"])
        b = env.runh("readme", slip, cap, 1.14)
        d = np.abs(a[0]["equity"].to_numpy() - b[0]["equity"].to_numpy()).max()
        assert a[2] == b[2]
        mx = max(mx, d); print(cap, slip, d, a[2], b[2])
print("max abs equity diff", mx); assert mx == 0
