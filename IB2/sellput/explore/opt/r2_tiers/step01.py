import json, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import *


def main():
    import polars as pl
    from lib import S, metrics, run, tier_defs
    # Step 0
    for t, caps in (("A", None), ("C", None), ("B4", S.TAIL_CAP["B4"])):
        d, w = tier_defs(t)
        eq, done, cut = run(d, w, 0.5, 25_000, scen=S.TAIL_SCEN, caps=caps)
        m = metrics(eq)
        print("repro", t, f"{m['cagr']:.2%} {m['dd']:.2%}", "cuts", cut)
    res = {}
    with Pool(7) as pool:
        for t in ("A", "C"):
            ws = pool.map(worst_book, [(t, c) for c in COND12])
            res[t] = caps_from(ws)
            print(t, "caps", res[t])
    (OUT / "caps.json").write_text(json.dumps({t: {str(k): v for k, v in c.items()} for t, c in res.items()}, indent=1))
    # verify no cuts
    with Pool(7) as pool:
        for t in ("A", "C"):
            pts = pool.map(point, [(f"{t}3", t, 1.0, False, res[t], 1.0, c) for c in COND12])
            print(t, "cuts under caps_T:", [p["cuts"] for p in pts])


if __name__ == "__main__":
    main()
