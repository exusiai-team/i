import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # explore/：_base、_yf 等公共模块
from _synth import *
for t, end in (("SOXL", date(2026, 9, 24)), ("TQQQ", date(2026, 8, 31))):
    daily, q, feats, ch = load_local(t, end=end)
    s = Surface(t, q, feats)
    print(t, "surface R2", round(s.r2, 3), "coef", np.round(s.b_s, 3))
    print(np.round(s.rs, 3))
    # 例：S=100, iv7=0.8, T=21d 的 0.30Δ / 0.10Δ 行权价与 IV
    for iv7 in (0.5, 0.8, 1.2):
        Ks = np.arange(40, 100.5, 0.5); T = 21 / 365
        v = s.iv(100, Ks, T, iv7); dl = -put_delta(100, Ks, T, v)
        k30 = Ks[np.argmin(abs(dl - 0.30))]; k10 = Ks[np.argmin(abs(dl - 0.10))]
        print(f"  iv7 {iv7}: K30 {k30} iv {s.iv(100, k30, T, iv7)[0]:.3f} | K10 {k10} iv {s.iv(100, k10, T, iv7)[0]:.3f} | atm21 {s.iv(100, 100, T, iv7)[0]:.3f}")
