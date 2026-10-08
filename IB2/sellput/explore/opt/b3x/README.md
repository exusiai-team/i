# B3 之上的因素与预算分配探索（否决）

结论与理由写在 `.agents/notes/implemented/feature/2026-09-29-b3-book-tail-budget.md` 的 Alternatives considered。

| 脚本 | 内容 | 产物 |
|---|---|---|
| `factors.py` | 9 个开仓日可知因素 × 逐笔每单位风险收益，IS 三分位切点，IS / REP 分开 | `out/factors.csv` |
| `alloc_scaled.py` | 等比例 / 排序的缩放族对 B3 的双优检验 | `out/alloc_scaled.csv` |
| `tilt.py` | 在 B3 上加因素倾斜、按 IS 效率排序、等比例分摊，对照 B3 族前沿与 B3 本身（12 条件） | `out/tilt.csv` |

```
PYTHONUTF8=1 POLARS_MAX_THREADS=2 .venv/Scripts/python.exe IB2/sellput/explore/opt/b3x/factors.py
PYTHONUTF8=1 POLARS_MAX_THREADS=2 .venv/Scripts/python.exe IB2/sellput/explore/opt/b3x/tilt.py
```

注意：加了尾部预算后，"B2 × k"族的收益随 k 不单调，`gain_pp` 的前沿插值只在单调段有意义，判断以对 B3 的直接差值为主。
