import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sel import *


def main():
    p1 = pl.concat([pl.read_csv(OUT / "p1.csv"), pl.read_csv(OUT / "p1b.csv")], how="diagonal_relaxed")
    g1, s1 = select(p1, "B4", "B4s", ["CB", "CB4"])
    s1.write_csv(OUT / "selection_part1_ext.csv")
    print("CB / CB4 incl. k<1.10"); print(s1.filter(pl.col("k") <= 1.2))
    p2 = pl.concat([pl.read_csv(OUT / "p2.csv"), pl.read_csv(OUT / "p2b.csv")], how="diagonal_relaxed")
    g2, s2 = select(p2, "A", "As", ["CA", "CA4", "A5"])
    s2.write_csv(OUT / "selection_part2_ext.csv")
    print("part 2 with A frontier extended to k'=2.6"); print(s2.filter(pl.col("fam").is_in(["CA", "CA4"]) & (pl.col("k") >= 0.78)))
    print(s2.filter(pl.col("fam") == "A5"))


if __name__ == "__main__":
    main()
