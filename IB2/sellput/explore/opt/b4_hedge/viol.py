import sys; sys.path.insert(0, "..")
import pickle, collections
import strategy as S
rows, base = pickle.load(open("grid.pkl", "rb")); caps = S.TAIL_CAP["B3"]
c = collections.Counter(); mag = 0
for r in rows:
    for wd in (4, 0):
        w = r["w4" if wd == 4 else "w0"]
        for j in range(11):
            if w[j] < -caps[wd][j] - 1e-9:
                c[(wd, j, r["k"], r["cap"])] += 1; mag = max(mag, -w[j] - caps[wd][j])
print(c, mag)
bv = 0
for key, v in base.items():
    for wd in (4, 0):
        for j in range(11):
            if v[2][wd][j] < -caps[wd][j] - 1e-9: bv += 1
print("base violations", bv)
