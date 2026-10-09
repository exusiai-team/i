"""路径面板的列式存储与按格子惰性读取。

面板 = 每个 (wd, H, Δ, 宽度) 格子里每个开仓日一条路径 dict（panel.py 的 one() 输出）。原来整份 pickle 一次读进来：
长面板 IWM 7 万条路径解开后上 GB，unified 开 14 个进程、每个进程都把 IWM / SPY / RUTW 全读进来（约 27 GB），
可每个档位只用到 330 个格子里的十几个。

现在存成 panel_<SYM>[_x].parquet：一行一条路径，标量一列、数组一个 List 列，按格子排序、行组 1,000 行；
Panel(sym)[格子] 才去读这个格子（过滤下推到行组统计），读过的格子留在进程里。
读出的 dict 与原 pickle 逐位相同：键的顺序、各值的类型（final 原是 int 或 float、数组 float64 / int64、dates 是 date 列表），
格子内开仓日的顺序和各格子的顺序也同原来（列 i = 原 pickle 里的行号）。
只有 pickle 没有 parquet（或 pickle 更新）时，第一次读会就地转一次；pickle 不删（out/ 的免费档面板入库）。
"""
from __future__ import annotations

import pickle
from collections.abc import Mapping
from pathlib import Path

import numpy as np
import polars as pl

KEY = ("wd", "H", "delta", "width")
FIELDS = ("t0", "E", "Ks", "Kl", "S", "final", "fee", "m", "h", "dS", "iv", "F", "tl", "dates", "sym", "wd", "H", "delta", "width")
ARRS = {"m": pl.Float64, "h": pl.Float64, "dS": pl.Float64, "iv": pl.Float64, "F": pl.Float64, "tl": pl.Int64}
SCHEMA = {"i": pl.Int64, "wd": pl.Int64, "H": pl.Int64, "delta": pl.Float64, "width": pl.Float64, "t0": pl.Date, "E": pl.Date,
          "Ks": pl.Float64, "Kl": pl.Float64, "S": pl.Float64, "final": pl.Float64, "final_int": pl.Boolean, "fee": pl.Float64,
          "sym": pl.String, **{k: pl.List(v) for k, v in ARRS.items()}, "dates": pl.List(pl.Date)}
ROW_GROUP = 1_000


def write(rows: list[dict], path: Path):
    """路径 dict 列表 → parquet（原子写）。"""
    for r in rows:
        if tuple(r) != FIELDS:
            raise ValueError(f"面板字段变了：{tuple(r)}")
    cols = {"i": range(len(rows)), **{k: [r[k] for r in rows] for k in SCHEMA if k not in ("i", "final_int")},
            "final_int": [isinstance(r["final"], int) for r in rows]}
    df = pl.DataFrame({k: pl.Series(k, v, dtype=SCHEMA[k], strict=False) for k, v in cols.items()})
    df = df.sort(*KEY, "i", maintain_order=True)
    tmp = path.with_suffix(".tmp")
    df.write_parquet(tmp, row_group_size=ROW_GROUP, statistics=True)
    tmp.replace(path)


def _source(pkl: Path) -> Path:
    """pkl 对应的 parquet；没有或比 pkl 旧就先转一次。"""
    pq = pkl.with_suffix(".parquet")
    if pkl.exists() and (not pq.exists() or pq.stat().st_mtime_ns < pkl.stat().st_mtime_ns):
        write(pickle.loads(pkl.read_bytes()), pq)
    return pq


def _records(df: pl.DataFrame) -> list[dict]:
    """行 → 路径 dict 列表，按原行号顺序。"""
    df = df.sort("i")
    out = {k: df[k].to_list() for k in ("t0", "E", "Ks", "Kl", "S", "fee", "sym", "wd", "H", "delta", "width", "dates")}
    out["final"] = [int(v) if b else v for v, b in zip(df["final"].to_list(), df["final_int"].to_list())]
    for k in ARRS:
        s = df[k]
        flat = s.explode().to_numpy().astype(np.int64 if k == "tl" else np.float64, copy=False)
        out[k] = np.split(flat, np.cumsum(s.list.len().to_numpy())[:-1])
    return [{f: out[f][j] for f in FIELDS} for j in range(df.height)]


def _paths(df: pl.DataFrame) -> dict:
    """一个格子的行 → {t0: 路径 dict}，按原行号顺序。"""
    return {p["t0"]: p for p in _records(df)}


def rows(pkl: Path) -> list[dict]:
    """整份面板按原顺序的路径列表（同原来的 pickle.loads；cells.py 这类要扫全部路径的用）。"""
    return _records(pl.read_parquet(_source(pkl)))


class Panel(Mapping):
    """(wd, H, Δ, 宽度) → {t0: 路径 dict}，按格子惰性读取；接口同原来的 dict（get / [] / in / 迭代 / len）。
    files：基本面板在前、扩展面板在后（两者格子不重叠）。"""

    def __init__(self, files: list[Path]):
        self.files = [_source(f) for f in files if f.exists() or f.with_suffix(".parquet").exists()]
        self._cache: dict = {}
        keys = pl.concat([pl.scan_parquet(f).group_by(*KEY).agg(pl.col("i").min()).with_columns(pl.lit(n).alias("f"))
                          for n, f in enumerate(self.files)]).sort("f", "i").collect() if self.files else None
        self._keys = [] if keys is None else list(zip(*(keys[k].to_list() for k in KEY)))
        self._set = set(self._keys)

    def __getitem__(self, key):
        if key not in self._set:
            raise KeyError(key)
        if key not in self._cache:
            cond = pl.all_horizontal(pl.col(k) == v for k, v in zip(KEY, key))
            out = {}
            for f in self.files:
                df = pl.scan_parquet(f).filter(cond).collect()
                if df.height:
                    out.update(_paths(df))
            self._cache[key] = out
        return self._cache[key]

    def __iter__(self):
        return iter(self._keys)

    def __len__(self):
        return len(self._keys)

    def __contains__(self, key):
        return key in self._set
