"""#41 第29轮：按记录 66 事先登记的规则判三个变体（gate.evaluate，不写 results.csv / RESULT 总览，不登记）。
另报记录 28 底线要的 IS $1M（从 FULL $1M 截出）。
用法（IB2/ 下）：python -B -W ignore sellput/explore/r29/gate.py → out/gate.md"""
import sys
from pathlib import Path

IB2 = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(IB2))
from scripts import spec  # noqa: E402
from scripts.__main__ import load_market  # noqa: E402
from scripts.evaluate import gate  # noqa: E402
from scripts.evaluate.metrics import summary  # noqa: E402
from scripts.plugin import registry  # noqa: E402

PAIRS = (("VS15W50", "VS15"), ("VS15MIDW50", "VS15MID"), ("VS15W33", "VS15"), ("VS15W100", "VS15"))


def fmt(s):
    return f"{s['cagr']:.1%} / {s['maxdd']:.1%} / {s['calmar']:.2f}"


def main():
    sts = {n: registry.get(n) for p in PAIRS for n in p}
    m = load_market(list(sts.values()))
    out = []
    for new, base in PAIRS:
        v = gate.evaluate(sts[new], sts[base], m)
        n, b = v.numbers["new"], v.numbers["base"]
        is1 = {k: summary(v.numbers[f"runs_{k}"]["FULL_1M"].until(spec.IS_END)) for k in ("new", "base")}
        out += [v.markdown(), "",
                "| | 新 | 对照 |", "|---|---|---|",
                *(f"| {k} | {fmt(n[k])} | {fmt(b[k])} |" for k in ("FULL", "IS", "OOS", "FULL_1M")),
                f"| IS_1M | {fmt(is1['new'])} | {fmt(is1['base'])} |", ""]
        print("\n".join(out[-9:]), flush=True)
    (Path(__file__).parent / "out" / "gate.md").write_text("\n".join(out))


if __name__ == "__main__":
    main()
