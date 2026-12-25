"""数据剔除名单（engine/exclude.py）：名单里的部分读不到，补回的改读另存文件，本机没有补回文件时按剔除处理。
用临时目录里的小文件和手写名单，不读本机真实数据；最后一组检查仓库里的两张表本身。"""
import csv
import os
import tempfile
import unittest
from datetime import date, time
from pathlib import Path
from unittest import mock

import polars as pl

from scripts.engine import exclude as X
from scripts.engine import market as mk

D1, D2, D3 = date(2024, 5, 1), date(2024, 5, 2), date(2024, 5, 3)
E1, E2 = date(2024, 5, 3), date(2024, 5, 17)
EX = ["code", "level", "dataset", "underlying", "start", "end", "t0", "t1", "scope", "reason"]
RP = ["code", "dataset", "underlying", "start", "end", "t0", "t1", "scope", "files", "contracts"]
P = {"interval": "1m", "start": "0930", "end": "1600", "max_dte": 45}
ymd = lambda d: d.year * 10000 + d.month * 100 + d.day


def eod(days=(D1, D2, D3), bid=1.0, sym_rows=((E1, 100.0, "C"), (E2, 101.0, "P"))):
    """EOD 研究视图。"""
    r = [(d, e, k, x, bid, bid + 0.1, 1.05, 7, 1, 1) for d in days for e, k, x in sym_rows]
    return pl.DataFrame(r, orient="row", schema={"date": pl.Date, "expiration": pl.Date, "strike": pl.Float64, "right": pl.String, "bid": pl.Float64,
                                                 "ask": pl.Float64, "close": pl.Float64, "volume": pl.Int64, "bid_size": pl.Int64, "ask_size": pl.Int64})


def quotes(days=(D1, D2), bid=1.0, mins=(time(10, 0), time(10, 1), time(10, 2), time(15, 50)), rows=((E1, 100.0, "C"), (E2, 101.0, "P"))):
    """1 分钟报价研究视图。"""
    r = [(d, m, e, k, x, bid, bid + 0.1 if bid else 0.0, 1, 1) for d in days for m in mins for e, k, x in rows]
    return pl.DataFrame(r, orient="row", schema={"date": pl.Date, "minute": pl.Time, "expiration": pl.Date, "strike": pl.Float64, "right": pl.String,
                                                 "bid": pl.Float64, "ask": pl.Float64, "bid_size": pl.Int64, "ask_size": pl.Int64})


def raw(v: pl.DataFrame) -> pl.DataFrame:
    """研究视图 → 原生格式（补回文件存的样子）。"""
    out = v.with_columns(pl.col("date", "expiration").dt.strftime("%Y%m%d").cast(pl.Int32))
    return out.with_columns((pl.col("minute").to_physical() // 1_000_000).cast(pl.Int32).alias("ms_of_day")).drop("minute") if "minute" in v.columns else out


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        for n in ("EXCLUDE", "REPLACE", "DATA"):
            p = mock.patch.object(X, n, self.root / {"EXCLUDE": "e.csv", "REPLACE": "r.csv", "DATA": "data"}[n])
            p.start()
            self.addCleanup(p.stop)
        self.lists()

    def lists(self, ex=(), rp=()):
        for n, h, rows in (("e.csv", EX, ex), ("r.csv", RP, rp)):
            with open(self.root / n, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(h)
                w.writerows(rows)
        X._tables.cache_clear()
        self.addCleanup(X._tables.cache_clear)

    def store(self, rel: str, df: pl.DataFrame) -> str:
        p = self.root / "data" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        df.write_parquet(p)
        return rel

    def eod(self, df=None, sym="AAA"):
        return X.clean((eod() if df is None else df).lazy(), "option-eod", sym, D1, D3).collect()

    def quote(self, df=None, sym="AAA", p=P):
        return X.clean((quotes() if df is None else df).lazy(), "option-quote", sym, D1, D2, p).collect()


def row(ds, sym, a, b, scope, t0="", t1="", level="drop"):
    return ["T", level, ds, sym, a, b, t0, t1, scope, "测试"]


class Drop(Base):
    def test_day_and_range_and_star(self):
        self.lists([row("option_eod", "AAA", D1, D2, "day"), row("option_eod", "*", D3, D3, "day"), row("option_eod", "BBB", D1, D3, "day")])
        self.assertEqual(self.eod().height, 0)
        self.assertEqual(self.eod(sym="CCC")["date"].unique().sort().to_list(), [D1, D2])

    def test_notes_joins_and_other_datasets_do_nothing(self):
        self.lists([row("option_eod", "AAA", D1, D3, "day", level="note"), row("*", "AAA", D1, D3, "join"), row("option_oi", "AAA", D1, D3, "day")])
        lf = eod().lazy()
        self.assertIs(X.clean(lf, "option-eod", "AAA", D1, D3), lf)
        self.assertEqual(X.fingerprint("option_eod", "AAA", D1, D3), "")

    def test_close_quote_keeps_volume_and_trade_keeps_quotes(self):
        self.lists([row("option_eod", "AAA", D1, D1, "close_quote"), row("option_eod", "AAA", D2, D2, "trade")])
        g = {d: self.eod().filter(pl.col("date") == d) for d in (D1, D2, D3)}
        self.assertEqual(set(g[D1]["ask"]) | set(g[D1]["bid"]), {0.0})
        self.assertEqual(set(g[D1]["volume"]), {7})
        self.assertEqual(set(g[D2]["bid"]), {1.0})
        self.assertEqual(g[D2]["volume"].null_count(), 2)
        self.assertEqual((set(g[D3]["bid"]), set(g[D3]["volume"])), ({1.0}, {7}))

    def test_time_window_is_inclusive(self):
        self.lists([row("option_quote_1m", "*", D1, D1, "time", "10:00", "10:01")])
        got = self.quote()
        self.assertEqual(got.filter(pl.col("date") == D1)["minute"].unique().sort().to_list(), [time(10, 2), time(15, 50)])
        self.assertEqual(got.filter(pl.col("date") == D2).height, 8)

    def test_far_expiries_and_strikes(self):
        self.lists([row("option_quote_1m", "AAA", D1, D1, "dte>=11"), row("option_eod", "AAA", D1, D1, "strike%5")])
        self.assertEqual(self.quote().filter(pl.col("date") == D1)["expiration"].unique().to_list(), [E1])
        self.assertEqual(self.eod().filter(pl.col("date") == D1)["strike"].to_list(), [100.0])

    def test_unknown_scope_is_an_error(self):
        self.lists([row("option_eod", "AAA", D1, D1, "whole")])
        with self.assertRaises(ValueError):
            self.eod()

    def test_switch_off(self):
        self.lists([row("option_eod", "AAA", D1, D3, "day")])
        with mock.patch.dict(os.environ, {"IB2_EXCLUDE": "0"}):
            self.assertEqual(self.eod().height, 6)

    def test_renamed_ticker_uses_old_code_before_the_switch(self):
        a, b = date(2022, 6, 8), date(2022, 6, 9)
        self.lists([row("option_eod", "FB", a, a, "day"), row("option_eod", "FB", b, b, "day")])
        got = X.clean(eod((a, b)).lazy(), "option-eod", "META", a, b).collect()
        self.assertEqual(got["date"].unique().to_list(), [b])


class Replace(Base):
    def test_close_quotes_are_overlaid(self):
        f = self.store("rebuilt/eod.parquet", raw(eod((D1,), 2.0, ((E1, 100.0, "C"),)).select("date", "expiration", "strike", "right", "bid", "ask")))
        self.lists(rp=[["A1", "option_eod", "AAA", D1, D1, "", "", "close_quote", f, ""]])
        got = self.eod(eod(bid=0.0).with_columns(pl.lit(0.0).alias("ask"))).filter(pl.col("date") == D1)
        self.assertEqual(got.sort("strike")["bid"].to_list(), [2.0, 0.0])      # 没补上的合约仍是 0
        self.assertEqual(got["volume"].to_list(), [7, 7])
        self.assertEqual(got.columns, eod().columns)

    def test_refill_files_may_have_different_columns(self):
        v = raw(eod((D1, D2), 2.0).select("date", "expiration", "strike", "right", "bid", "ask"))
        a = self.store("rebuilt/a.parquet", v.filter(pl.col("date") == ymd(D1)))
        b = self.store("rebuilt/b.parquet", v.filter(pl.col("date") == ymd(D2)).with_columns(quote_time=pl.lit("16:15")))
        self.lists(rp=[["A2", "option_eod", "AAA", d, d, "", "", "close_quote", f, ""] for d, f in ((D1, a), (D2, b))])
        got = self.eod(eod(bid=0.0).with_columns(pl.lit(0.0).alias("ask")))
        self.assertEqual(got.group_by("date").agg(pl.col("bid").max()).sort("date")["bid"].to_list(), [2.0, 2.0, 0.0])

    def test_trade_columns_are_overlaid(self):
        f = self.store("rebuilt/agg.parquet", raw(eod((D1,), 1.0, ((E1, 100.0, "C"),)).with_columns(pl.lit(99, pl.Int64).alias("volume"))
                                                  .select("date", "expiration", "strike", "right", "close", "volume")))
        self.lists(rp=[["A3", "option_eod", "AAA", D1, D1, "", "", "trade", f, ""]])
        got = self.eod(eod().with_columns(pl.lit(0, pl.Int64).alias("volume")))
        self.assertEqual(got.filter(pl.col("date") == D1).sort("strike")["volume"].to_list(), [99, 0])
        self.assertEqual(set(got.filter(pl.col("date") != D1)["volume"]), {0})

    def test_contracts_replace_old_rows_and_follow_the_file_group(self):
        a = self.store("rebuilt/AAA_quote_1m_0930-1600_dte45_202405.parquet", raw(quotes((D1,), 3.0, rows=((E2, 101.0, "P"),))))
        b = self.store("rebuilt/AAA_quote_1m_0930-1600_dte10_202405.parquet", raw(quotes((D1,), 9.0, rows=((E1, 100.0, "C"),))))
        self.lists(rp=[["C2", "option_quote_1m", "AAA", D1, D1, "", "", "contracts", f"{a}|{b}", "20240517:101:P"]])
        got = self.quote().filter(pl.col("date") == D1)
        self.assertEqual(got.height, 8)
        self.assertEqual(dict(got.group_by("strike").agg(pl.col("bid").max()).iter_rows()), {100.0: 1.0, 101.0: 3.0})     # 只用同规格的 dte45

    def test_minutes_replace_only_the_window(self):
        v = quotes((D1,), 5.0, mins=(time(10, 0), time(10, 1)))
        self.store("rebuilt/w_part01.parquet", raw(v.head(1)))
        self.store("rebuilt/w_part02.parquet", raw(v.tail(-1)))
        self.lists(rp=[["F7", "option_quote_1m", "AAA", D1, D1, "10:00", "10:01", "time", "rebuilt/w_part*.parquet", ""]])
        got = self.quote(quotes(bid=0.0)).filter(pl.col("date") == D1).sort("minute")
        self.assertEqual(got["bid"].to_list(), [5.0] * 4 + [0.0] * 4)

    def test_far_expiries_are_added_or_stay_dropped(self):
        rows = [["C7", "option_quote_1m", "AAA", D1, D1, "", "", "dte>=11", "refetched/far.parquet", ""]]
        near = quotes((D1,), rows=((E1, 100.0, "C"),))
        self.lists(rp=rows)
        self.assertEqual(self.quote().filter(pl.col("date") == D1)["expiration"].unique().to_list(), [E1])     # 本机没有补回文件
        self.store("refetched/far.parquet", raw(quotes((D1,), 6.0, rows=((E2, 101.0, "P"),))))
        got = self.quote(near)
        self.assertEqual(dict(got.group_by("expiration").agg(pl.col("bid").max()).iter_rows()), {E1: 1.0, E2: 6.0})
        self.assertEqual(got.height, 8)

    def test_whole_day_is_added(self):
        f = self.store("remapped/d.parquet", raw(eod((D2,), 4.0)))
        self.lists(rp=[["C3", "option_eod", "AAA", D2, D2, "", "", "day", f, ""]])
        got = self.eod(eod((D1, D3)))
        self.assertEqual(got.group_by("date").len().sort("date").rows(), [(D1, 2), (D2, 2), (D3, 2)])
        self.assertEqual(set(got.filter(pl.col("date") == D2)["bid"]), {4.0})

    def test_missing_file_drops_the_bad_part(self):
        self.lists(rp=[["A1", "option_eod", "AAA", D1, D1, "", "", "close_quote", "rebuilt/none.parquet", ""],
                       ["C3", "option_eod", "AAA", D2, D2, "", "", "day", "remapped/none.parquet", ""],
                       ["C2", "option_quote_1m", "AAA", D1, D1, "", "", "contracts", "rebuilt/none.parquet", "20240517:101:P"],
                       ["F7", "option_quote_1m", "AAA", D2, D2, "10:00", "10:02", "time", "rebuilt/none_part*.parquet", ""],
                       ["C9", "option_quote_1m", "BBB", D1, D1, "", "", "add", "refetched/none.parquet", ""]])
        got = self.eod()
        self.assertEqual(set(got.filter(pl.col("date") == D1)["ask"]), {0.0})
        self.assertEqual(got.filter(pl.col("date") == D2).height, 0)
        q = self.quote()
        self.assertEqual(q.filter(pl.col("date") == D1)["strike"].unique().to_list(), [100.0])
        self.assertEqual(q.filter(pl.col("date") == D2)["minute"].unique().to_list(), [time(15, 50)])
        self.assertEqual(self.quote(sym="BBB").height, 16)
        self.assertIn("本机没有补回文件", X.report(["AAA"]))

    def test_other_datasets_never_fall_back_to_the_old_rows(self):
        self.lists(rp=[["C8", "option_trade_quote", "AAA", D1, D1, "", "", "day", "remapped/x.parquet", ""]])
        lf = eod((D1, D2)).lazy()
        self.assertEqual(X.clean(lf, "option-trade-quote", "AAA", D1, D2).collect()["date"].unique().to_list(), [D2])


class Fingerprint(Base):
    def test_changes_with_list_and_files(self):
        fp = lambda: X.fingerprint("option_eod", "AAA", D1, D3)     # noqa: E731
        self.lists([row("option_eod", "AAA", D1, D1, "day")])
        one = fp()
        self.lists([row("option_eod", "AAA", D1, D2, "day")])
        self.assertNotEqual(one, fp())
        self.assertEqual(X.fingerprint("option_eod", "AAA", D3, D3), "")
        self.lists(rp=[["C3", "option_eod", "AAA", D2, D2, "", "", "day", "remapped/d.parquet", ""]])
        gone = fp()
        self.store("remapped/d.parquet", raw(eod((D2,))))
        self.assertNotEqual(gone, fp())


class InMarket(Base):
    """接在 market.py 的读取里：快照、分钟路径、EOD 链。"""

    def test_snapshot_does_not_fall_back_to_quotes_before_the_gap(self):
        self.lists([row("option_quote_1m", "*", D1, D1, "time", "10:01", "10:05")])
        minutes = (time(10, 0), time(10, 2), time(15, 50))
        f = [self.root / f"{m:%H%M}_x.parquet" for m in minutes]
        with mock.patch("thetadl.load_cached", lambda *a, **k: quotes().lazy()):
            mk._snapshot_month("AAA", P, minutes, D1, D2, tuple(f))
        got = pl.concat([pl.read_parquet(x) for x in f])
        self.assertEqual(got.group_by("date", "minute").len().sort("date", "minute").rows(),
                         [(D1, time(10, 0), 2), (D1, time(15, 50), 2), (D2, time(10, 0), 2), (D2, time(10, 2), 2), (D2, time(15, 50), 2)])

    def test_raw_day_and_eod_chain(self):
        self.lists([row("option_quote_1m", "AAA", D1, D1, "time", "10:00", "10:01"), row("option_eod", "AAA", D2, D2, "day")])
        with mock.patch("thetadl.load_cached", lambda ep, *a, **k: (eod() if ep == "option-eod" else quotes((D1,))).lazy()), \
                mock.patch.object(mk, "_raw_params", lambda *a: P), mock.patch.object(mk, "CACHE", self.root / "c"), \
                mock.patch.object(mk, "_eod_fingerprint", lambda *a: ()):
            self.assertEqual(mk._raw_day("AAA", D1).collect()["minute"].unique().sort().to_list(), [time(10, 2), time(15, 50)])
            on = mk._eod_chain("AAA", mk.Need(45), D1, D3)
            with mock.patch.dict(os.environ, {"IB2_EXCLUDE": "0"}):
                off = mk._eod_chain("AAA", mk.Need(45), D1, D3)
        self.assertEqual((on["date"].unique().sort().to_list(), off["date"].unique().sort().to_list()), ([D1, D3], [D1, D2, D3]))


class Tables(unittest.TestCase):
    """仓库里的两张表：能读、写法合法、一处不同时在两张表里。"""

    def test_tables_are_valid(self):
        scopes = {"day", "time", "close_quote", "trade", "greeks", "join", "contracts", "add"}
        with open(X.EXCLUDE, encoding="utf-8", newline="") as f:
            ex = list(csv.DictReader(f))
        with open(X.REPLACE, encoding="utf-8", newline="") as f:
            rp = list(csv.DictReader(f))
        self.assertGreater(len(ex), 0)
        for r in ex + rp:
            self.assertTrue(r["scope"] in scopes or r["scope"].startswith(("dte>=", "strike%")), r)
            self.assertLessEqual(r["start"], r["end"])
            self.assertEqual(r["scope"] == "time", bool(r["t0"] and r["t1"]), r)
        for r in ex:
            self.assertIn(r["level"], ("drop", "note"))
            self.assertFalse(r["reason"][:1] in "=+-@", r)
        for r in rp:
            self.assertTrue(all(p.split("/")[0] in ("rebuilt", "refetched", "remapped") and ".." not in p for p in r["files"].split("|")), r)
        k = lambda r: (r["dataset"], r["underlying"], r["start"], r["scope"])     # noqa: E731
        self.assertEqual({k(r) for r in ex if r["level"] == "drop"} & {k(r) for r in rp}, set())
        X._tables(X.EXCLUDE, X.REPLACE)


if __name__ == "__main__":
    unittest.main()
