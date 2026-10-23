"""数据层：交易日、日线、EOD 链、分钟链与路径；MarketView 不许看未来。用手写小表喂 Market.from_frames 检验规则；
真实数据只做冒烟（缺数据就跳过）。"""
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path

import numpy as np
import polars as pl

from scripts import spec
from scripts.engine.contract import OptionContract
from scripts.engine.market import FutureDataError, Market, MarketView, Need, _eod_from_minute, _read_daily, asof_snapshot

D1, D2, D3 = date(2026, 10, 12), date(2026, 10, 13), date(2026, 10, 14)
E = date(2026, 10, 16)


def frames():
    daily = {"IWM": pl.DataFrame({"date": [D1, D2, D3], "open": [1.0] * 3, "high": [1.0] * 3, "low": [1.0] * 3,
                                  "close": [200.0, 201.0, 199.0]}),
             "^GSPC": pl.DataFrame({"date": [D1, D2, D3], "open": [1.0] * 3, "high": [1.0] * 3, "low": [1.0] * 3,
                                    "close": [1.0] * 3})}
    eod = {"IWM": pl.DataFrame({"date": [D1, D1, D2], "expiration": [E] * 3, "strike": [200.0, 196.0, 200.0],
                                "right": ["P"] * 3, "bid": [1.5, 0.4, 1.2], "ask": [1.6, 0.45, 1.3]})}
    mins = [time(13, 30), time(13, 31), time(15, 50)]
    minute = {"IWM": pl.DataFrame({"date": [D2] * 6, "minute": mins * 2, "expiration": [E] * 6,
                                   "strike": [200.0] * 3 + [196.0] * 3, "right": ["P"] * 6,
                                   "bid": [1.4, 1.5, 1.3, 0.40, 0.41, 0.35], "ask": [1.5, 1.6, 1.4, 0.45, 0.46, 0.40]})}
    return Market.from_frames(daily, eod, minute)


class Calendar(unittest.TestCase):
    def test_days_from_gspc_within(self):
        m = frames()
        self.assertEqual(m.days(D2, D3), [D2, D3])
        self.assertEqual(m.days(), [D1, D2, D3])


def _hive_file(root, dataset: str, key: str) -> Path:
    """hive 根 root 下按标的分区的单文件（yf_daily / yf_raw）路径，目录建好。"""
    p = Path(root) / dataset / f"underlying={key}" / f"{key}.parquet"
    p.parent.mkdir(parents=True)
    return p


class Daily(unittest.TestCase):
    def test_close_and_missing(self):
        m = frames()
        self.assertEqual(m.close("IWM", D2), 201.0)
        self.assertIsNone(m.close("IWM", date(2026, 10, 15)))

    def test_daily_undoes_splits(self):
        # yf_daily 的 OHLC 已按拆股调整，拆股日以前乘回比例 = 当时真实成交价，与期权行权价一致
        with tempfile.TemporaryDirectory() as d:
            pl.DataFrame({"date": [date(2021, 3, 1), date(2021, 3, 2)], "open": [41.0, 43.0], "high": [43.0, 44.0],
                          "low": [40.0, 38.0], "close": [42.0, 38.5], "adj": [41.0, 37.4], "volume": [1500.0, 30.0]}
                         ).write_parquet(_hive_file(d, "yf_daily", "SOXL"))
            df = _read_daily("SOXL", Path(d), {"SOXL": ((date(2021, 3, 2), 15),)})
        self.assertEqual(df.columns, ["date", "open", "high", "low", "close"])
        self.assertEqual(df["close"].to_list(), [630.0, 38.5])
        self.assertEqual(df["open"].to_list(), [615.0, 43.0])
        self.assertEqual(df["high"].to_list(), [645.0, 44.0])

    def test_settle_ticker_mapping(self):
        self.assertEqual(Market.settle_ticker("RUTW"), "^RUT")
        self.assertEqual(Market.settle_ticker("SPXW"), "^GSPC")
        self.assertEqual(Market.settle_ticker("IWM"), "IWM")
        # #41 记录 54：迷你指数期权按指数收盘 / 10 现金交割
        self.assertEqual(Market.settle_ticker("MRUT"), "^RUT/10")
        self.assertEqual(Market.settle_ticker("XSP"), "^GSPC/10")

    def test_eod_from_minute(self):
        # #41 记录 55：MRUT 的 ThetaData EOD 快照在 17:16 取、收盘后没人报价（bid / ask 多为 0），
        # Need(eod_minute=16:00) 改用当天 16:00 分钟快照当收盘盘口：去掉 minute 列、按 eod_max_dte 截到期
        snap = pl.DataFrame({"date": [D1, D1, D1], "minute": [time(16, 0)] * 3, "expiration": [E, E, date(2026, 11, 20)],
                             "strike": [200.0, 196.0, 200.0], "right": ["P"] * 3, "bid": [1.5, 0.4, 3.0], "ask": [1.6, 0.45, 3.2]})
        eod = _eod_from_minute(snap, time(16, 0), 14)
        self.assertEqual(eod.columns, ["date", "expiration", "strike", "right", "bid", "ask"])
        self.assertEqual(eod["strike"].to_list(), [200.0, 196.0])
        self.assertEqual(Need().eod_minute, None)

    def test_scaled_daily(self):
        # "<TICKER>/<k>"：读 TICKER 的日线，OHLC 都 ÷ k（MRUT = RUT / 10、XSP = SPX / 10 的结算价）
        with tempfile.TemporaryDirectory() as d:
            pl.DataFrame({"date": [D1, D2], "open": [2400.0, 2410.0], "high": [2420.0, 2430.0], "low": [2390.0, 2400.0],
                          "close": [2405.0, 2415.5], "adj": [0.0, 0.0], "volume": [0, 0]}).write_parquet(_hive_file(d, "yf_daily", "_RUT"))
            df = _read_daily("^RUT/10", Path(d))
        self.assertEqual(df.columns, ["date", "open", "high", "low", "close"])
        self.assertEqual(df["close"].to_list(), [240.5, 241.55])
        self.assertEqual(df["open"].to_list(), [240.0, 241.0])


class Chains(unittest.TestCase):
    def test_eod_chain(self):
        c = frames().eod_chain("IWM", D1)
        self.assertEqual(c.height, 2)
        self.assertEqual(set(c.columns) >= {"expiration", "strike", "right", "bid", "ask"}, True)
        self.assertTrue(frames().eod_chain("IWM", D3).is_empty())

    def test_chain_arrays_match_frames(self):
        m = frames()
        K, call, b = m.chain_arrays("IWM", D1, None, ("strike", "right", "bid"))
        self.assertEqual(K.tolist(), m.eod_chain("IWM", D1)["strike"].to_list())
        self.assertEqual(call.tolist(), [False, False])
        self.assertEqual(b.tolist(), [1.5, 0.4])
        self.assertIsNone(m.chain_arrays("IWM", D3, None))
        exp = m.chain_arrays("IWM", D2, time(13, 30))[0]
        self.assertEqual(len(exp), 2)
        v = MarketView(m, datetime.combine(D2, time(13, 0)))
        with self.assertRaises(FutureDataError):
            v.chain_arrays("IWM", time(13, 30))
        with self.assertRaises(FutureDataError):
            v.chain_arrays("IWM")

    def test_extra_columns_kept(self):
        # Need(extra=("volume",)) 的列跟在链的标准列后面，切片照样带上
        m = frames()
        eod = {"IWM": pl.DataFrame({"date": [D1, D1], "expiration": [E] * 2, "strike": [200.0, 196.0], "right": ["P"] * 2,
                                    "bid": [1.5, 0.4], "ask": [1.6, 0.45], "volume": [300, 20]})}
        m = Market.from_frames({k: m._daily[k] for k in m._daily}, eod, {})
        c = m.eod_chain("IWM", D1)
        self.assertEqual(c.columns, ["expiration", "strike", "right", "bid", "ask", "volume"])
        self.assertEqual(c["volume"].to_list(), [300, 20])

    def test_minute_chain(self):
        c = frames().minute_chain("IWM", D2, time(13, 30))
        self.assertEqual(sorted(c["strike"].to_list()), [196.0, 200.0])
        self.assertIsNone(frames().minute_chain("IWM", D1, time(13, 30)))     # 那天没有分钟数据

    def test_quotes_for_legs(self):
        m = frames()
        s, l = OptionContract("IWM", E, 200.0, "P"), OptionContract("IWM", E, 196.0, "P")
        bid, ask = m.quotes([s, l], D2, time(15, 50))
        self.assertEqual(list(bid), [1.3, 0.35])
        bid, ask = m.quotes([s, l], D1, None)                                # None = EOD
        self.assertEqual(list(ask), [1.6, 0.45])
        bid, ask = m.quotes([s, l], D2, None)                                # 196P 当天 EOD 缺 → NaN
        self.assertTrue(bid[1] != bid[1])

    def test_minute_path(self):
        s = OptionContract("IWM", E, 200.0, "P")
        times, bid, ask = frames().minute_path([s], D2, time(13, 31), time(16, 0))
        self.assertEqual(times, [datetime(2026, 10, 13, 13, 31), datetime(2026, 10, 13, 15, 50)])
        self.assertEqual(bid.shape, (1, 2))


def _quote_file(root: Path, sym: str, name: str) -> Path:
    """hive 根 root 下 1 分钟报价的月分区文件路径（目录建好）。"""
    ym = name.rsplit("_", 1)[1][:6]
    d = root / "option_quote_1m" / f"underlying={sym}" / f"year={ym[:4]}" / f"month={ym[4:]}"
    d.mkdir(parents=True, exist_ok=True)
    return d / name


class RawGroup(unittest.TestCase):
    """minute_path 读原始分钟报价时挑哪组文件（#41 记录 63）：原来的"月份最多"那组盖住所需时段就照旧，盖不住才改挑盖得住的。"""
    def test_prefers_most_months_then_covering_window(self):
        from unittest import mock
        from scripts.engine import market as mk
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for ym in ("202101", "202102", "202103"):
                _quote_file(root, "RUTW", f"RUTW_quote_1m_1500-1600_dte10_{ym}.parquet").touch()
            _quote_file(root, "RUTW", "RUTW_quote_1m_0930-1600_dte1_202101.parquet").touch()
            with mock.patch.object(mk, "EXTRA", root):
                self.assertEqual(mk._raw_params("RUTW", ())["start"], "1500")
                self.assertEqual(mk._raw_params("RUTW", (time(15, 50), time(15, 59)))["start"], "1500")
                p = mk._raw_params("RUTW", (time(9, 45), time(13, 29)))
                self.assertEqual((p["start"], p["max_dte"]), ("0930", 1))

    def test_raw_day_reads_raw_without_day_cache(self):
        """minute_path 直接对原始月文件按腿读、不建按天缓存；_leg_rows 只留腿的行，按 (到期, 行权价, 方向, 分钟) 排序。"""
        from unittest import mock
        from scripts.engine import market as mk
        raw = pl.DataFrame({"date": [D2] * 4, "minute": [time(13, 31), time(13, 30), time(13, 30), time(13, 30)],
                            "expiration": [E] * 4, "strike": [200.0, 200.0, 196.0, 190.0], "right": ["P"] * 4,
                            "bid": [1.1, 1.0, 0.3, 0.1], "ask": [1.3, 1.2, 0.4, 0.2]})
        legs = [OptionContract("IWM", E, 200.0, "P"), OptionContract("IWM", E, 196.0, "P")]
        calls = []

        def fake_load(endpoint, sym, p, a, b, cache=None, lazy=False):
            calls.append((endpoint, sym, a, b, lazy))
            return raw.lazy()

        with tempfile.TemporaryDirectory() as d:
            root, cache = Path(d) / "raw", Path(d) / "cache"
            _quote_file(root, "IWM", "IWM_quote_1m_0930-1600_dte10_202610.parquet").touch()
            with mock.patch.object(mk, "EXTRA", root), mock.patch.object(mk, "CACHE", cache), \
                    mock.patch("thetadl.load_cached", fake_load):
                mm, li, bb, aa = mk._leg_rows(mk._raw_day("IWM", D2, (time(13, 30), time(13, 59))), legs)
            self.assertEqual(calls, [("option-quote", "IWM", D2, D2, True)])
            self.assertFalse(cache.exists())                                 # 不写按天缓存
        self.assertEqual(li.tolist(), [1, 0, 0])                             # 196 在前；200 按分钟
        self.assertEqual(mm.tolist(), [mk._ns(time(13, 30)), mk._ns(time(13, 30)), mk._ns(time(13, 31))])
        self.assertEqual((bb.tolist(), aa.tolist()), ([0.3, 1.0, 1.1], [0.4, 1.2, 1.3]))

    def test_leg_rows_on_disk(self):
        """_day_leg_rows = _leg_rows(_raw_day(...))；第二次只读落盘结果，不碰原始文件；原始文件内容更新才重算，只改修改时间不重算（#114）。"""
        import os
        from unittest import mock
        from scripts.engine import market as mk
        raw = pl.DataFrame({"date": [D2] * 4, "minute": [time(13, 30), time(13, 31), time(13, 30), time(13, 31)],
                            "expiration": [E] * 4, "strike": [200.0, 200.0, 196.0, 190.0], "right": ["P"] * 4,
                            "bid": [1.0, 1.1, 0.3, 0.1], "ask": [1.2, 1.3, 0.4, 0.2]})
        legs = [OptionContract("IWM", E, 196.0, "P"), OptionContract("IWM", E, 200.0, "P")]
        win = (time(13, 30), time(13, 59))
        with tempfile.TemporaryDirectory() as d:
            root, cache = Path(d) / "raw", Path(d) / "cache"
            src = _quote_file(root, "IWM", "IWM_quote_1m_0930-1600_dte10_202610.parquet")
            src.touch()
            with mock.patch.object(mk, "EXTRA", root), mock.patch.object(mk, "CACHE", cache), \
                    mock.patch("thetadl.load_cached", lambda *a, **k: raw.lazy()):
                want = mk._leg_rows(mk._raw_day("IWM", D2, win), legs)
                reads = []
                with mock.patch.object(mk, "_raw_day", lambda *a: reads.append(a) or raw.lazy()):
                    got = mk._day_leg_rows("IWM", D2, win, legs)
                    again = mk._day_leg_rows("IWM", D2, win, legs)
                    self.assertEqual(len(reads), 1)                          # 第二次只读 .npy
                    t = src.stat().st_mtime + 10
                    os.utime(src, (t, t))
                    mk._day_leg_rows("IWM", D2, win, legs)
                    self.assertEqual(len(reads), 1)                          # 只改修改时间（HF 下载、同步）→ 不重算
                    src.write_bytes(b"new content")
                    mk._day_leg_rows("IWM", D2, win, legs)
                    self.assertEqual(len(reads), 2)                          # 原始文件内容更新 → 重算
                for x in (got, again):
                    for a, b in zip(x, want):
                        self.assertTrue(np.array_equal(a, b) and a.dtype == b.dtype)
                self.assertFalse(got[2].flags.writeable)


class Snapshots(unittest.TestCase):
    def test_one_file_per_minute_shared_and_content_keyed(self):
        """分钟快照按 (标的, 时刻, 月) 存：时刻组合有重叠的共用文件，只建缺的时刻；指纹不变不重建，变了换名重建、删旧文件（#114）。"""
        from unittest import mock
        from scripts.engine import market as mk
        raw = pl.DataFrame({"date": [D2] * 5, "minute": [time(13, 29), time(13, 30), time(13, 59), time(15, 49), time(13, 30)],
                            "expiration": [E] * 5, "strike": [200.0] * 4 + [196.0], "right": ["P"] * 5,
                            "bid": [1.0, 1.1, 1.2, 1.3, 0.3], "ask": [1.1, 1.2, 1.3, 1.4, 0.4]})
        import os
        loads = []
        with tempfile.TemporaryDirectory() as d:
            root, cache = Path(d) / "raw", Path(d) / "cache"
            src = _quote_file(root, "IWM", "IWM_quote_1m_0930-1600_dte10_202610.parquet")
            src.write_bytes(b"v1")
            mk._quote_paths.cache_clear()
            mk._quote_params_in.cache_clear()
            self.addCleanup(mk._quote_paths.cache_clear)
            self.addCleanup(mk._quote_params_in.cache_clear)
            with mock.patch.object(mk, "EXTRA", root), mock.patch.object(mk, "CACHE", cache), \
                    mock.patch("thetadl.load_cached", lambda *a, **k: loads.append(a) or raw.lazy()):
                for ms, n in (((time(13, 30), time(15, 50)), 1), ((time(15, 50),), 1), ((time(14, 0), time(13, 30)), 2)):
                    got = mk._minute_snapshots("IWM", ms, D2, D2)
                    self.assertEqual(len(loads), n)                          # 15:50 共用；14:00 只建这一个时刻
                    want = asof_snapshot(raw.lazy(), ms).with_columns(pl.col("right").cast(mk.RIGHT))
                    self.assertTrue(got.equals(want))
                self.assertEqual(len(list((cache / "minute").glob("*.parquet"))), 3)
                t = src.stat().st_mtime + 100
                os.utime(src, (t, t))                                        # 只改修改时间（HF 同步）→ 不重建
                mk._minute_snapshots("IWM", (time(13, 30),), D2, D2)
                self.assertEqual(len(loads), 2)
                src.write_bytes(b"v2 longer")                                # 原始文件内容变了 → 换名重建
                mk._minute_snapshots("IWM", (time(13, 30),), D2, D2)
                self.assertEqual(len(loads), 3)
                self.assertEqual(len(list((cache / "minute").glob("IWM_1330_*.parquet"))), 1)     # 旧哈希文件删掉


class View(unittest.TestCase):
    def test_blocks_future_minutes_and_eod(self):
        v = MarketView(frames(), datetime(2026, 10, 13, 13, 30))
        v.minute_chain("IWM", time(13, 30))
        with self.assertRaises(FutureDataError):
            v.minute_chain("IWM", time(15, 50))
        with self.assertRaises(FutureDataError):
            v.eod_chain("IWM")                                               # 当天 EOD 要收盘后才可见
        self.assertEqual(v.eod_chain("IWM", D1).height, 2)                  # 前一天的可见

    def test_daily_close_visibility(self):
        v = MarketView(frames(), datetime(2026, 10, 13, 13, 30))
        self.assertEqual(v.close("IWM", D1), 200.0)
        with self.assertRaises(FutureDataError):
            v.close("IWM", D2)
        v2 = MarketView(frames(), datetime.combine(D2, spec.MARKET_CLOSE))
        self.assertEqual(v2.close("IWM", D2), 201.0)
        self.assertEqual(v2.history("IWM").height, 2)                       # 只到今天

    def test_closes_match_history(self):
        """closes = history(...)["close"].to_numpy()，可见性相同（#107 记录 8）。"""
        for now in (datetime(2026, 10, 13, 13, 30), datetime.combine(D2, spec.MARKET_CLOSE)):
            v = MarketView(frames(), now)
            for upto in (None, D1, D2):
                self.assertTrue(np.array_equal(v.closes("IWM", upto), v.history("IWM", upto)["close"].to_numpy()))

    def test_today(self):
        v = MarketView(frames(), datetime(2026, 10, 13, 13, 30))
        self.assertEqual((v.today, v.now.time()), (D2, time(13, 30)))


class Cached(unittest.TestCase):
    def test_key_carries_now(self):
        m, calls = frames(), []
        f = lambda: calls.append(1) or len(calls)  # noqa: E731
        a = MarketView(m, datetime.combine(D2, time(13, 30)))
        self.assertEqual(a.cached(("t.x",), f), 1)
        self.assertEqual(MarketView(m, a.now).cached(("t.x",), f), 1)            # 同一时刻：复用，不再算
        self.assertEqual(MarketView(m, datetime.combine(D2, time(15, 50))).cached(("t.x",), f), 2)   # 换时刻：重算
        self.assertEqual(len(calls), 2)


class Asof(unittest.TestCase):
    def test_last_valid_quote_at_or_before_minute(self):
        raw = pl.DataFrame({"date": [D2] * 4, "minute": [time(13, 28), time(13, 29), time(13, 30), time(13, 31)],
                            "expiration": [E] * 4, "strike": [200.0] * 4, "right": ["P"] * 4,
                            "bid": [1.40, 1.45, 0.0, 1.60], "ask": [1.50, 1.55, 0.0, 1.70]})   # 13:30 那一笔无效（0 / 0）
        snap = asof_snapshot(raw.lazy(), (time(13, 30), time(13, 31))).sort("minute")
        self.assertEqual(snap["minute"].to_list(), [time(13, 30), time(13, 31)])
        self.assertEqual(snap["bid"].to_list(), [1.45, 1.60])                # 13:30 取 13:29 的有效报价

    def test_bid_zero_is_valid_ask_zero_is_not(self):
        raw = pl.DataFrame({"date": [D2] * 2, "minute": [time(13, 29), time(13, 30)], "expiration": [E] * 2,
                            "strike": [150.0] * 2, "right": ["P"] * 2, "bid": [0.0, 0.0], "ask": [0.05, 0.0]})
        snap = asof_snapshot(raw.lazy(), (time(13, 30),))
        self.assertEqual((snap["bid"][0], snap["ask"][0]), (0.0, 0.05))

    def test_matches_brute_force(self):
        """单遍分桶 + 铺开 与 逐时刻"截至该分钟最后一笔有效报价"逐值相同：报价稀疏、跨几个时刻才有一笔、晚于最后时刻的、无效的。"""
        import random
        rnd = random.Random(7)
        rows = []
        for d in (D1, D2):
            for k in (100.0, 101.0, 102.0, 103.0):
                for r in ("C", "P"):
                    for mi in sorted(rnd.sample(range(570, 960), rnd.randint(0, 12))):
                        b = rnd.choice([0.0, 1.0, 2.0, 3.0])
                        rows.append((d, time(mi // 60, mi % 60), E, k, r, b, b + rnd.choice([-0.5, 0.0, 0.1, 0.2])))
        raw = pl.DataFrame(rows, schema=["date", "minute", "expiration", "strike", "right", "bid", "ask"], orient="row")
        mins = (time(9, 45), time(10, 30), time(13, 30), time(15, 50))
        got = asof_snapshot(raw.lazy(), mins)
        ok = raw.filter((pl.col("ask") > 0) & (pl.col("bid") >= 0) & (pl.col("ask") >= pl.col("bid")))
        want = []
        for m in mins:
            for (d, e, k, r), g in ok.filter(pl.col("minute") <= m).group_by("date", "expiration", "strike", "right"):
                row = g.sort("minute").row(-1, named=True)
                want.append((d, m, e, k, r, row["bid"], row["ask"]))
        want = pl.DataFrame(want, schema=got.schema, orient="row").sort("date", "minute", "expiration", "strike", "right")
        self.assertGreater(got.height, 20)
        self.assertTrue(got.equals(want))


IB2 = Path(__file__).resolve().parents[2]


@unittest.skipUnless((IB2 / "data" / "extra" / "yf_daily" / "underlying=IWM").exists(), "no local data")
class RealSmoke(unittest.TestCase):
    def test_loads_real_slice(self):
        m = Market.load({"IWM": dict(eod_max_dte=14, minutes=(time(13, 30),))}, start=date(2025, 3, 3), end=date(2025, 3, 7))
        self.assertEqual(len(m.days()), 5)
        c = m.minute_chain("IWM", date(2025, 3, 3), time(13, 30))
        self.assertGreater(c.height, 50)
        self.assertGreater(m.eod_chain("IWM", date(2025, 3, 3)).height, 50)
        self.assertGreater(m.close("IWM", date(2025, 3, 3)), 100)


if __name__ == "__main__":
    unittest.main()
