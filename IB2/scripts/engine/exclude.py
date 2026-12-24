"""数据剔除名单：核查认定不能用的 (数据集, 标的, 日期, 时段)，读数据时跳过；已补回的日子改读另存的文件（#133）。
  名单在 scripts/data_exclude.csv，改读表在 scripts/data_replace.csv，由核查每补回一批、复查过就更新：补好的从前一张挪到后一张。
  market.py 读原始期权数据的三处（EOD 链、分钟快照、分钟路径）都经 clean()，策略和评估不用改。

  data_exclude.csv  code, level, dataset, underlying, start, end, t0, t1, scope, reason
    level       drop = 跳过；note = 只提醒（影响小或没法证实），读数据时不理会
    underlying  * = 这个数据集的全部标的；start..end、t0..t1（美东）两头都算在内，t0 空 = 整天
    scope       day 整天；time 只是 t0..t1 这段；close_quote 收盘 bid / ask（成交量还能用）；trade 收盘价与成交量（报价还能用）；
                greeks 标的价、IV、Greeks（Greeks 的行整行跳过）；dte>=N 到期 N 天以上的合约；strike%N 行权价不是 N 的倍数的合约；
                join 代码换了公司：start 与 end 两边不能连成一条序列，单日读取不受影响，这里不处理
  data_replace.csv  code, dataset, underlying, start, end, t0, t1, scope, files, contracts
    files       另存的文件，相对 data/（= HF bucket 的根），多个用 | 隔开，* 是通配；scope 是原文件里坏掉的那部分，含义同上，另有
                contracts 只是其中几张合约、add 原文件只是少了合约。contracts 列出坏合约：YYYYMMDD:行权价:C，多张用 | 隔开
    本机没有这些文件时，按坏掉的那部分剔除，不会退回去读旧的坏数据。
环境变量 IB2_EXCLUDE=0 关掉（只为复现加名单以前的数字）。"""
from __future__ import annotations

import csv
import hashlib
import os
import sys
from dataclasses import dataclass
from datetime import date, time, timedelta
from functools import lru_cache
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent / "download"))
from paths import DATA  # noqa: E402

EXCLUDE, REPLACE = HERE / "data_exclude.csv", HERE / "data_replace.csv"
ENDPOINT = {"option-eod": "option_eod", "option-quote": "option_quote_1m", "option-oi": "option_oi",
            "option-trade-quote": "option_trade_quote", "option-greeks-eod": "option_greeks_eod", "option-greeks1": "option_greeks1_1m"}
_CONTRACT = ["date", "expiration", "strike", "right"]


@dataclass(frozen=True)
class Entry:
    code: str
    start: date
    end: date
    t0: time | None
    t1: time | None
    scope: str
    files: tuple[str, ...] = ()
    contracts: tuple[tuple[date, float, str], ...] = ()

    def cut(self, a: date, b: date) -> "Entry | None":
        """与 [a, b] 的交集；不相交为 None。"""
        lo, hi = max(self.start, a), min(self.end, b)
        return None if lo > hi else Entry(self.code, lo, hi, self.t0, self.t1, self.scope, self.files, self.contracts)


def enabled() -> bool:
    return os.environ.get("IB2_EXCLUDE", "1") != "0"


def _clock(s: str) -> time | None:
    return time.fromisoformat(s) if s else None


def _contract(s: str) -> tuple[date, float, str]:
    e, k, r = s.split(":")
    return date(int(e[:4]), int(e[4:6]), int(e[6:])), float(k), r


@lru_cache(maxsize=None)
def _tables(exclude: Path, replace: Path) -> tuple[dict, dict]:
    """两张表 → {(数据集, 标的): [Entry]}。每个进程读一次（约 40 ms）。"""
    drop: dict = {}
    swap: dict = {}
    with open(exclude, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["level"] == "drop" and r["scope"] != "join":
                drop.setdefault((r["dataset"], r["underlying"]), []).append(
                    Entry(r["code"], date.fromisoformat(r["start"]), date.fromisoformat(r["end"]), _clock(r["t0"]), _clock(r["t1"]), r["scope"]))
    with open(replace, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            swap.setdefault((r["dataset"], r["underlying"]), []).append(
                Entry(r["code"], date.fromisoformat(r["start"]), date.fromisoformat(r["end"]), _clock(r["t0"]), _clock(r["t1"]), r["scope"],
                      tuple(r["files"].split("|")), tuple(_contract(x) for x in r["contracts"].split("|") if x)))
    return drop, swap


def _names(sym: str, a: date, b: date) -> list[tuple[str, date, date]]:
    """读 sym 的 [a, b] 实际读到哪几个代码的数据：改过名的（thetadl.RENAMES，如 META ← FB）启用日前读旧代码。"""
    import thetadl
    ren = thetadl.RENAMES.get(sym)
    if not ren or a >= ren[1]:
        return [(sym, a, b)]
    old, d = ren
    return [(old, a, min(b, d - timedelta(days=1)))] + ([(sym, d, b)] if b >= d else [])


def entries(dataset: str, sym: str, a: date, b: date) -> tuple[list[Entry], list[Entry]]:
    """(要剔除的, 有补回文件的)，都已裁到 [a, b]。"""
    if not enabled():
        return [], []
    out: tuple[list, list] = ([], [])
    for i, t in enumerate(_tables(EXCLUDE, REPLACE)):
        for s, lo, hi in _names(sym, a, b):
            for e in (*t.get((dataset, s), ()), *t.get((dataset, "*"), ())):
                if (c := e.cut(lo, hi)) is not None:
                    out[i].append(c)
    return out


def _local(e: Entry) -> list[Path]:
    """e 的补回文件里本机有的；有一个（或一组通配）找不到就返回空，整条按剔除处理。"""
    out = []
    for f in e.files:
        p = DATA / f
        got = sorted(p.parent.glob(p.name)) if "*" in p.name else [p] if p.exists() else []
        if not got:
            return []
        out += got
    return out


def fingerprint(dataset: str, sym: str, a: date, b: date) -> str:
    """[a, b] 里管得到 sym 的名单条目和本机补回文件的内容指纹，给派生缓存的键用；没有条目为空串（原来的缓存照样命中）。"""
    import thetadl
    drop, swap = entries(dataset, sym, a, b)
    if not drop and not swap:
        return ""
    got = [[(p.name, thetadl.fingerprint(p)) for p in _local(e)] for e in swap]
    return hashlib.sha1(repr((drop, swap, got)).encode()).hexdigest()[:16]


def _on(es: list[Entry]) -> pl.Expr:
    """date 落在这些条目里（单日的合成一个 is_in）。"""
    one = sorted({e.start for e in es if e.start == e.end})
    cond = [pl.col("date").is_between(e.start, e.end) for e in es if e.start != e.end]
    return pl.any_horizontal(*([pl.col("date").is_in(one)] if one else []), *cond)


def _drop(lf: pl.LazyFrame, es: list[Entry], clock: str) -> pl.LazyFrame:
    """按 scope 去掉研究视图 lf 里的行（或清掉列）。"""
    by: dict = {}
    for e in es:
        by.setdefault(e.scope, []).append(e)
    names = lf.collect_schema().names()
    keep = []
    for scope, x in by.items():
        if scope in ("day", "greeks"):
            keep.append(~_on(x))
        elif scope == "time":
            keep += [~((pl.col("date").is_between(e.start, e.end)) & pl.col(clock).is_between(e.t0, _minute_end(e.t1))) for e in x]
        elif scope == "close_quote":
            lf = lf.with_columns(pl.when(_on(x)).then(0.0).otherwise(pl.col(c)).alias(c) for c in ("bid", "ask"))     # 0 = 没有报价
        elif scope == "trade":
            lf = lf.with_columns(pl.when(_on(x)).then(None).otherwise(pl.col(c)).alias(c) for c in ("close", "volume") if c in names)
        elif scope.startswith("dte>="):
            keep.append(~(_on(x) & ((pl.col("expiration") - pl.col("date")).dt.total_days() >= int(scope[5:]))))
        elif scope.startswith("strike%"):
            keep.append(~(_on(x) & (pl.col("strike") % float(scope[7:]) != 0)))
        elif scope == "contracts":
            for e in x:
                hit = pl.any_horizontal((pl.col("expiration") == c[0]) & (pl.col("strike") == c[1]) & (pl.col("right") == c[2]) for c in e.contracts)
                keep.append(~(pl.col("date").is_between(e.start, e.end) & hit) if e.contracts else ~_on([e]))
        elif scope != "add":
            raise ValueError(f"data_exclude.csv / data_replace.csv: unknown scope {scope!r}")
    return lf.filter(pl.all_horizontal(keep)) if keep else lf


def _minute_end(t: time) -> time:
    """名单的时刻写到分；逐笔、逐秒数据里 t1 那一分钟整分都算在内（1 分钟报价的行都在整分上，不受影响）。"""
    return t.replace(second=59, microsecond=999999)


def _swap(lf: pl.LazyFrame, endpoint: str, scope: str, es: list[tuple[Entry, list[Path]]], p: dict | None) -> pl.LazyFrame:
    """把同一类补回文件一次并进研究视图 lf：原文件里同一合约（time：同一合约同一分钟）的行让位给补回的。"""
    import thetadl
    on = _on([e for e, _ in es])
    if scope in ("close_quote", "trade"):                 # 只补列：按合约覆盖；补回文件里没有的合约，报价照旧（仍是 0），成交 = 当天没有
        files = sorted({f for _, x in es for f in x})
        cols = ("bid", "ask") if scope == "close_quote" else ("close", "volume")
        new = (pl.scan_parquet(files).select(thetadl._ymd_date("date").alias("date"), thetadl._ymd_date("expiration").alias("expiration"),
                                             pl.col("strike").cast(pl.Float64), pl.col("right").cast(pl.String),
                                             pl.col(cols[0]).cast(pl.Float64).alias("_0"), pl.col(cols[1]).alias("_1"))
               .filter(on).unique(_CONTRACT, keep="any"))
        lf = lf.join(new, on=_CONTRACT, how="left", maintain_order="left")
        put = pl.col("_1") > 0 if scope == "close_quote" else on
        lf = lf.with_columns(pl.when(put).then(pl.col(x).fill_null(0)).otherwise(pl.col(c)).cast(t).alias(c)
                             for x, c, t in zip(("_0", "_1"), cols, (pl.Float64, pl.Float64 if scope == "close_quote" else pl.Int64)))
        return lf.drop("_0", "_1")
    files = set()
    for _, x in es:                                       # 有同规格（时段、dte）的补回文件就只用那份，没有就全用、按口径裁
        same = [f for f in x if p and "start" in p and f"_{p['start']}-{p['end']}_dte{p['max_dte']}_" in f.name]
        files |= set(same or x)
    where = [on]
    if p and p.get("max_dte") is not None:
        where.append((pl.col("expiration") - pl.col("date")).dt.total_days() <= p["max_dte"])
    if p and "start" in p:
        where.append(pl.col("minute").is_between(*(time(int(p[k][:2]), int(p[k][2:])) for k in ("start", "end"))))
    key = _CONTRACT + (["minute"] if endpoint == "option-quote" else [])
    new = pl.concat([thetadl.research_view(pl.scan_parquet(f), endpoint, sort=False, where=where) for f in sorted(files)]
                    ).unique(key, keep="any").select(lf.collect_schema().names())
    key = _CONTRACT + (["minute"] if scope == "time" else [])
    old = lf.filter(on).join(new.select(key).unique(), on=key, how="anti", maintain_order="left")
    return pl.concat([lf.filter(~on), old, new])


def clean(lf: pl.LazyFrame, endpoint: str, sym: str, a: date, b: date, params: dict | None = None) -> pl.LazyFrame:
    """[a, b] 的研究视图（惰性）→ 先并进本机有的补回文件，再去掉名单里的部分。没有条目时原样返回（不多一步查询）。
    params：分钟报价的文件组（interval / start / end / max_dte），补回文件按它裁成同样的口径。"""
    drop, swap = entries(ENDPOINT[endpoint], sym, a, b)
    todo, by = list(drop), {}
    for e in swap:
        files = _local(e) if endpoint in ("option-eod", "option-quote") else []     # 别的数据集框架不读，补回的一律先当作剔除
        if files:
            by.setdefault(e.scope if e.scope in ("close_quote", "trade", "time") else "rows", []).append((e, files))
        else:
            todo.append(e)
    for scope, es in by.items():
        lf = _swap(lf, endpoint, scope, es, params)
    return _drop(lf, todo, "time" if endpoint == "option-trade-quote" else "minute") if todo else lf


def cut_minutes(df: pl.DataFrame, sym: str, a: date, b: date) -> pl.DataFrame:
    """as-of 快照（date, minute, …）里落在剔除时段的时刻整条去掉：as-of 会拿断档前的旧报价顶上，那正是要避开的。"""
    drop, swap = entries("option_quote_1m", sym, a, b)
    es = [e for e in drop + [e for e in swap if not _local(e)] if e.scope == "time"]
    return _drop(df.lazy(), es, "minute").collect() if es else df


def report(syms) -> str:
    """命令行 python -m scripts exclude <标的…>：名单里管到这些标的的条目数，以及本机还缺哪些补回文件。"""
    lines, miss = [], set()
    for s in syms:
        for ds in ("option_eod", "option_quote_1m"):
            drop, swap = entries(ds, s, date.min, date.max)
            gone = [e for e in swap if not _local(e)]
            miss |= {f for e in gone for f in e.files}
            lines.append(f"{s} {ds}：剔除 {len(drop)} 条；已补回 {len(swap)} 条，其中 {len(gone)} 条本机没有补回文件（按剔除处理）")
    if miss:
        lines.append(f"缺 {len(miss)} 个补回文件（或通配），在 HF bucket 的 {'、'.join(sorted({f.split('/')[0] for f in miss}))} 目录下，同步到 data/ 下同名目录即可")
    return "\n".join(lines)
