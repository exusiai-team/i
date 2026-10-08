#!/usr/bin/env python
"""b2_execution_audit 的离线自测（unittest）。

原则：只读仓库数据；本进程唯一可写的位置是 tempfile 临时目录；联网被 block_network 拦住，
       缺什么就断言"缺"（例如没有分钟期权文件），不把未知当成通过。

运行：
  PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
  .venv/Scripts/python.exe -m unittest discover -s IB2/sellput/explore/opt/b2_execution_audit -p "test_audit.py" -v
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import audit  # noqa: E402  （audit 自己也会把 opt/ 加进 sys.path）


def setUpModule():
    """先断网、再用本地只读 yf 覆盖所有已加载模块，防止任何 -m unittest 调用触发下载/重建缓存。"""
    audit.block_network()
    import books, chain, final, plan, signals, strategy  # noqa: F401
    res = audit.install_local_yf()
    assert res["unpatched_remaining"] == [], f"yf_daily 未被完全替换：{res}"


class TestOfflineGuards(unittest.TestCase):
    def test_local_yf_daily_reads_cache_and_raises_when_missing(self):
        df = audit.local_yf_daily("SPY")
        self.assertGreater(df.height, 1000)
        self.assertIn("date", df.columns)
        with self.assertRaises(FileNotFoundError):
            audit.local_yf_daily("NOT_A_REAL_TICKER")

    def test_install_local_yf_patches_every_holder(self):
        import books, chain, data, signals
        res = audit.install_local_yf()
        self.assertEqual(res["unpatched_remaining"], [])
        self.assertEqual(res["original_binding_module"], "yfdata")   # 实现在 IB2/download/yfdata.py，data 只转引
        for mod in (data, chain, signals, books):
            self.assertIs(mod.yf_daily, audit.local_yf_daily, f"{mod.__name__}.yf_daily 未替换")

    def test_network_is_blocked(self):
        import socket
        with self.assertRaises(audit.OfflineViolation):
            socket.getaddrinfo("example.com", 443)


class TestSanitize(unittest.TestCase):
    def test_json_safe_types(self):
        import numpy as np
        got = audit.sanitize({"d": date(2026, 9, 25), "t": datetime(2026, 9, 25, 15, 50),
                              "nan": np.float32("nan"), "inf": float("inf"), "arr": np.array([1, 2]),
                              "nested": [np.int64(3), {"x": np.bool_(True)}]})
        self.assertEqual(got["d"], "2026-09-25")
        self.assertEqual(got["t"], "2026-09-25T15:50:00")
        self.assertIsNone(got["nan"])
        self.assertIsNone(got["inf"])
        self.assertEqual(got["arr"], [1, 2])
        self.assertEqual(got["nested"][0], 3)
        self.assertIs(got["nested"][1]["x"], True)
        json.dumps(got, allow_nan=False)          # 不允许 NaN/Infinity 也能序列化


class TestMinuteQuoteEvidence(unittest.TestCase):
    def test_raw_eod_reports_keep_timezones_not_intraday_quotes(self):
        fams = audit.theta_families()
        f = fams["theta_callput_dte50"]
        self.assertGreater(f["n_files"], 0)
        self.assertFalse(f["all_files_have_intraday_timestamp"])
        for name, meta in f["schema_sample"].items():
            self.assertIn('created', meta["timestamp_columns"], name)
            self.assertIn('last_trade', meta["timestamp_columns"], name)
            self.assertTrue(meta["timezone_recorded"], name)

    def test_data_dir_distinguishes_eod_report_timestamps(self):
        scan = audit.data_dir_timestamp_scan()
        self.assertGreater(scan["n_files"], 0)
        self.assertEqual(scan["option_like_with_timestamp"], [])
        self.assertEqual(scan["iwm_spy_with_timestamp"], [])
        self.assertGreater(len(scan['eod_report_timestamp_files']), 0)

    def test_schema_scan_detects_intraday_option_file(self):
        import polars as pl
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "sub").mkdir()
            ts = [datetime(2026, 9, 25, 15, 46), datetime(2026, 9, 25, 15, 50)]
            pl.DataFrame({"ts": ts, "expiration": [date(2026, 10, 2)] * 2, "right": ["P", "P"],
                          "strike": [100.0, 95.0], "bid": [1.0, 0.5], "ask": [1.1, 0.6]}
                         ).write_parquet(root / "sub" / "iwm_min.parquet")
            pl.DataFrame({"date": [date(2026, 9, 25)], "bid": [1.0]}).write_parquet(root / "day.parquet")
            scan = audit.data_dir_timestamp_scan(root)
            self.assertEqual(scan["n_files"], 2)
            self.assertEqual(len(scan["option_like_with_timestamp"]), 1)
            self.assertTrue(scan["option_like_with_timestamp"][0]["path"].endswith("iwm_min.parquet"))
            self.assertTrue(scan["iwm_spy_with_timestamp"][0].endswith("iwm_min.parquet"))

    def test_intraday_name_scan_is_bounded_and_flags_truncation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for i in range(3):
                (root / f"x_1m_{i}.csv").write_text("ts,px\n0,1\n", encoding="utf-8")
            scan = audit.intraday_scan(root, max_files=1)
            self.assertTrue(scan["truncated"])
            self.assertLessEqual(len(scan["hits"]), 2)


class TestEvidenceIntegrity(unittest.TestCase):
    def test_grep_line_never_invents_line_numbers(self):
        self.assertIsNone(audit.grep_line(HERE / "audit.py", r"__no_such_marker_zzz__"))

    def test_alignment_refs_all_resolve(self):
        alg = audit.alignment()
        self.assertEqual(len(alg["rows"]), 7)
        for row in alg["rows"]:
            for r in row["refs"]:
                self.assertIsNotNone(r["line"], f"{row['id']} 的引用没定位到：{r['text']}")
        for r in alg["live_entry_point"] + alg["backtest_entry_point"]:
            self.assertIsNotNone(r["line"], r["text"])

    def test_clock_refs_resolve(self):
        clk = audit.clock_report()
        for r in clk["refs"]:
            self.assertIsNotNone(r["line"], r["text"])
        self.assertIn("not_stored", clk["last_quote_time"])
        self.assertTrue(clk["sample_rows"])

    def test_blocker_code_refs_resolve(self):
        """blockers 的证据引文必须由 grep 现场定位；定位不到要现形，不能写死行号。"""
        scan = {"scanned_name_hits": 0, "dirs_walked": 0, "iwm_spy_option_like_intraday_files": [],
                "iwm_spy_named_intraday_files": []}
        fams = audit.theta_families()
        pairing = audit.target_contract_pairing(audit.b2_trades()["trades"])
        for b in audit.blockers(scan, fams, audit.clock_report(), {"n_files": 0, "option_like_with_timestamp": []},
                                pairing):
            self.assertTrue(b["evidence"], b["id"])
            for e in b["evidence"]:
                if "line" in e:                      # code_ref 形式
                    self.assertNotIn("MARKER_NOT_FOUND", str(e["text"]), f"{b['id']}: {e}")
                    self.assertIsNotNone(e["line"], f"{b['id']} 的引用没定位到：{e['text']}")


class TestFomcReadonly(unittest.TestCase):
    def test_missing_day_confirmed_and_patched_in_memory(self):
        trades = [{"stream": "spy_thu6", "t0": "2023-06-08", "exp": "2023-06-16"},
                  {"stream": "spy_thu6", "t0": "2023-06-15", "exp": "2023-06-23"},
                  {"stream": "iwm_fri1", "t0": "2023-06-08", "exp": "2023-06-12"}]
        got = audit.fomc_audit(trades)
        self.assertFalse(got["has_2023_06_14"])
        self.assertEqual(got["fomc_min"], "2023-07-26")
        self.assertEqual(got["n_trades_dropped_by_patch"], 1)
        hit = got["trades_dropped_by_patch"][0]
        self.assertEqual((hit["stream"], hit["t0"], hit["E"]), ("spy_thu6", "2023-06-08", "2023-06-16"))
        self.assertFalse(got["in_memory_patch_only"]["written_to_disk"])


class TestB2Reproduction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = audit.b2_trades()
        cls.repro = audit.portfolio_repro(cls.built["trades"])

    def test_all_stream_caches_present_and_counted(self):
        import strategy
        self.assertEqual(self.built["missing_caches"], [])
        self.assertEqual(len(self.built["per_stream"]), len(strategy.TIERS["B2"]))
        self.assertEqual(sum(v["n_after_fomc_gate"] for v in self.built["per_stream"].values()),
                         len(self.built["trades"]))
        for x in self.built["trades"]:
            self.assertIn("stream", x.info)
            self.assertIn("w", x.info)

    def test_reference_numbers_reproduce(self):
        r = self.repro
        self.assertEqual(round(r["cagr"], 4), 2.3617, f"cagr 复现失败：{r['cagr']}")
        self.assertEqual(round(r["maxdd"], 4), -0.1681, f"maxdd 复现失败：{r['maxdd']}")
        self.assertEqual(round(r["sharpe_trading_days_ffill"], 3), 3.973)
        self.assertEqual(round(r["worst_m"], 4), -0.0985)

    def test_counts_invariants(self):
        trs = self.built["trades"]
        cal = sorted({d for x in trs for d in x.dates})
        cnt = audit.counts(trs, self.repro["done"], cal)
        self.assertEqual(cnt["delta_tolerance"]["n_open_day_rows_not_found_in_enriched"], 0)
        self.assertEqual(cnt["delta_tolerance"]["n_open_day_rows_delta_nan"], 0)
        self.assertEqual(cnt["delta_tolerance"]["n_trades"], cnt["delta_tolerance"]["n_checked"])
        self.assertEqual(cnt["tp_limit"]["trigger_violations"], [])
        self.assertEqual(cnt["settle_join"]["n_missing"], 0)
        self.assertGreater(cnt["tp_limit"]["n_tp_exits"], 0)
        self.assertGreater(cnt["expiry_close"]["n_hold_to_expiry_trades"], 0)


class TestEndToEnd(unittest.TestCase):
    def test_main_writes_only_out(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "audit.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = audit.main(["--out", str(out), "--max-scan", "400", "--demo-day", "2026-09-25"])
            self.assertEqual(rc, 0)
            got = json.loads(out.read_text(encoding="utf-8"))
        self.assertIn("future_data_contract", got)
        self.assertIn("quote_ts（tz-aware, America/New_York）", got["future_data_contract"]["per_leg_required"])
        # 交付口径：本地只有 EOD，15:45–15:55 的 IWM/SPY 分钟 NBBO 不存在 -> 必须 fail closed
        self.assertFalse(got["minute_quote_availability"]["scan"]["truncated"])
        self.assertEqual(got["minute_quote_availability"]["verdict_iwm_spy"], "not_available_locally")
        self.assertEqual(got["minute_quote_availability"]["verdict_ib2_data_root"], "not_available_locally")
        self.assertEqual(got["minute_proxy_guard"]["n_option_quote_schema_iwm_spy"], 0)
        self.assertFalse(got["minute_proxy_guard"]["workspace_scan_truncated"])
        self.assertEqual(got["fomc_readonly_check"]["n_trades_dropped_by_patch"], 3)
        self.assertTrue(got["b2_trade_set"]["reference_crosscheck"]["match"])
        self.assertEqual(got["meta"]["yf_daily_patch"]["unpatched_remaining"], [])
        self.assertTrue(got["plan_replay_demo"].get("output"), got["plan_replay_demo"].get("error"))
        # 新章节必须落盘且自洽
        self.assertEqual(got["target_contract_pairing"]["eod_same_day"]["n_found"],
                         got["target_contract_pairing"]["n_legs_expected"])
        self.assertEqual(got["target_contract_pairing"]["intraday_1545_1555"]["n_found"], 0)
        self.assertTrue(got["reference_crosscheck"]["all_match"])
        self.assertEqual(got["reference_crosscheck"]["n_conditions"], 6)
        self.assertEqual(got["reference_crosscheck"]["basis"]["own_calendar_baseline"]["n_trade_set"], [982])
        self.assertEqual(got["reference_crosscheck"]["basis"]["unified_baseline"]["n_trade_set"], [979])
        self.assertEqual(got["b2_trade_set"]["reference_numbers"]["basis"],
                         "own_calendar_no_fomc_patch（原日历，不补 2023-06-14；与统一基准不可混比）")
        self.assertEqual(set(got["scope_verdicts"]["counts_by_status"]), {"available", "unsupported", "not_testable"})
        self.assertEqual(sum(got["scope_verdicts"]["counts_by_status"].values()), len(got["scope_verdicts"]["items"]))

    def test_truncated_workspace_scan_is_declared_not_conclusive(self):
        """--max-scan 截断时不能下"本地没有分钟盘口"的结论（fail closed 到 not_testable）。"""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "audit.json"
            with contextlib.redirect_stdout(io.StringIO()):
                rc = audit.main(["--out", str(out), "--max-scan", "5", "--demo-day", "2026-09-25"])
            self.assertEqual(rc, 0)
            got = json.loads(out.read_text(encoding="utf-8"))
        self.assertTrue(got["minute_quote_availability"]["scan"]["truncated"])
        self.assertEqual(got["minute_quote_availability"]["verdict_iwm_spy"], "scan_truncated_not_conclusive")
        self.assertEqual(got["minute_quote_availability"]["verdict_ib2_data_root"], "not_available_locally")
        self.assertTrue(got["minute_proxy_guard"]["workspace_scan_truncated"])
        minute = next(i for i in got["scope_verdicts"]["items"] if i["id"] == "minute_nbbo_1545_1555")
        self.assertEqual(minute["status"], "not_testable")


class TestIntradayClassification(unittest.TestCase):
    """分钟/tick 文件按 schema 分类：只有"合约身份 + 双边报价"才算期权盘口，K 线不能冒充 NBBO。"""

    def test_classify_timestamped_file_by_schema(self):
        self.assertEqual(audit.classify_timestamped_file(
            {"columns": ["ts", "expiration", "right", "strike", "bid", "ask"]}), "option_quote_schema")
        self.assertEqual(audit.classify_timestamped_file(
            {"columns": ["ts", "expiration", "strike", "close"]}), "option_price_series_schema")
        self.assertEqual(audit.classify_timestamped_file(
            {"columns": ["date", "open", "high", "low", "close", "volume"]}), "underlying_bars")
        self.assertEqual(audit.classify_timestamped_file({"columns": ["ts", "note"]}), "timestamp_only_meta")

    def test_has_option_schema_reads_csv_header(self):
        # CSV 只看列名会漏掉本地 SPX 期权分钟/tick 报价 -> 必须查表头
        self.assertTrue(audit.has_option_schema({"header": "ts,symbol,expiration,strike,right,bid,ask"}))
        self.assertFalse(audit.has_option_schema({"header": "ts,symbol,open,high,low,close,volume"}))
        self.assertFalse(audit.has_option_schema({"columns": ["date", "strike", "close"]}))

    def test_data_dir_scan_flags_csv_option_quote_by_header(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "IWM_quote_1m.csv").write_text(
                "ts,symbol,expiration,strike,right,bid,ask\n0,IWM,2026-10-02,100.0,P,1.0,1.1\n", encoding="utf-8")
            (root / "IWM_bars_1m.csv").write_text("ts,open,high,low,close,volume\n0,1,2,0,1,5\n", encoding="utf-8")
            scan = audit.data_dir_timestamp_scan(root)
            self.assertEqual(scan["n_files"], 2)
            self.assertEqual(len(scan["option_like_with_timestamp"]), 1)
            self.assertTrue(scan["option_like_with_timestamp"][0]["path"].endswith("IWM_quote_1m.csv"))
            # iwm_spy_with_timestamp 是按文件名宽松匹配（K 线也算进来）：2 个都命中，但只有 1 个是 schema 期权
            self.assertEqual(len(scan["iwm_spy_with_timestamp"]), 2)
            self.assertTrue(any(p.endswith("IWM_quote_1m.csv") for p in scan["iwm_spy_with_timestamp"]))

    def test_proxy_guard_flags_iwm_option_minute_file_and_excludes_bars(self):
        scan = {"truncated": False, "hits": [
            {"path": "IB/sample_data/IWM/IWM_quote_1m.csv", "bytes": 11,
             "header": ["timestamp,symbol,expiration,strike,right,bid,ask", "x"]},
            {"path": "IB2/data/ib/IWM_1m.parquet", "bytes": 12,
             "columns": ["date", "open", "high", "low", "close", "volume"]}]}
        got = audit.intraday_artifact_classes(scan, {"timestamp_files": []})
        self.assertFalse(got["workspace_scan_truncated"])
        self.assertEqual(got["n_option_quote_schema"], 1)
        self.assertEqual(got["n_option_quote_schema_iwm_spy"], 1)
        self.assertEqual(got["option_quote_schema_by_underlying_token"], {"IWM": 1})
        self.assertEqual(got["usable_as_option_nbbo"], ["IB/sample_data/IWM/IWM_quote_1m.csv"])
        self.assertIn("IB2/data/ib/IWM_1m.parquet", got["underlying_bar_files"])
        self.assertIn("IB2/data/ib/IWM_1m.parquet", got["iwm_spy_named_intraday_files"])


class TestTargetContractPairing(unittest.TestCase):
    """B2 目标合约能不能在开仓日当天配上报价：EOD 层 vs 15:45–15:55 层。"""

    @classmethod
    def setUpClass(cls):
        cls.pairing = audit.target_contract_pairing(audit.b2_trades()["trades"])

    def test_no_trade_set_fails_closed(self):
        self.assertEqual(audit.target_contract_pairing([])["status"], "not_testable")

    def test_pairing_invariants(self):
        p = self.pairing
        self.assertEqual(p["status"], "available")
        eod = p["eod_same_day"]
        self.assertEqual(eod["n_found"] + eod["n_missing"], p["n_legs_expected"])
        self.assertLessEqual(p["n_unique_contracts"], p["n_legs_expected"])
        self.assertEqual(eod["two_sided"], min(eod["bid_gt0"], eod["ask_gt0"]))
        self.assertLessEqual(eod["crossed_or_locked"], eod["n_found"])
        # 本地零个 IWM/SPY 期权分钟文件 -> 逐腿 15:45–15:55 配对必须全缺
        self.assertEqual(p["intraday_1545_1555"]["n_found"], 0)
        self.assertEqual(p["intraday_1545_1555"]["n_missing"], p["n_legs_expected"])
        self.assertEqual(p["verdict"], "eod_pairing_available_intraday_pairing_absent")

    def test_eod_rows_without_bid_carry_zero_bid_size(self):
        """审计结论"bid<=0 的行 bid_size 也是 0"必须与数据一致（mid 只能由 ask 单边代理）。"""
        eod = self.pairing["eod_same_day"]
        self.assertEqual(eod["bid_size_0"], eod["n_found"] - eod["bid_gt0"])


class TestReferenceCrosscheck(unittest.TestCase):
    """只读复现父代理 b2_acceptance/reference_results.json 的六条件统一基准。"""

    @classmethod
    def setUpClass(cls):
        cls.ref = audit.reference_crosscheck()

    def test_six_conditions_all_reproduced(self):
        r = self.ref
        self.assertEqual(r["status"], "available")
        self.assertEqual(r["reference_owner"], "parent_verifier")
        self.assertEqual(r["reference_calendar_patch"], ["2023-06-14"])
        self.assertEqual(r["n_conditions"], 6)
        self.assertTrue(r["all_match"], [c for c in r["conditions"] if c["status"] != "reproduced"])
        for c in r["conditions"]:
            self.assertEqual(c["status"], "reproduced", c)
            self.assertTrue(c["trades"]["match"], c)
            self.assertEqual(c["n_unpatched"], 982)
            self.assertEqual(c["n_patched"], 979)
            self.assertEqual(c["missing_caches"], [])
        self.assertLessEqual(r["max_abs_diff"], 1e-9)

    def test_two_baselines_labeled_and_never_mixed(self):
        """原日历基准（n=982，对齐笔记）与统一基准（补 2023-06-14，n=979，对齐父代理）必须并列标注、不可混比。"""
        r = self.ref
        b = r["basis"]
        self.assertEqual(b["unified_baseline"]["id"], "unified_baseline_calendar_patch_2023_06_14")
        self.assertEqual(b["unified_baseline"]["calendar_patch"], ["2023-06-14"])
        self.assertEqual(b["unified_baseline"]["n_trade_set"], [979])
        self.assertEqual(b["own_calendar_baseline"]["id"], "own_calendar_no_fomc_patch")
        self.assertEqual(b["own_calendar_baseline"]["calendar_patch"], [])
        self.assertEqual(b["own_calendar_baseline"]["n_trade_set"], [982])
        self.assertIn("禁止跨基准", b["rule"])
        for c in r["conditions"]:
            self.assertEqual(c["basis"], "unified_baseline_calendar_patch_2023_06_14", c)
            own = c["own_calendar_baseline"]
            self.assertEqual(own["basis"], "own_calendar_no_fomc_patch", c)
            self.assertEqual(own["n_trade_set"], 982)
            self.assertNotEqual(c["n_patched"], own["n_trade_set"])
            for m in ("cagr", "dd", "sharpe", "worst_m", "sharpe_full"):
                self.assertEqual(c[m]["basis"], "unified_baseline_calendar_patch_2023_06_14")
        base = next(c for c in r["conditions"] if c["capital"] == 25000 and c["slip"] == 0.5)
        own = base["own_calendar_baseline"]["rounded"]
        self.assertEqual((float(own["cagr"]), float(own["maxdd"]), float(own["sharpe_trading_days_ffill"]),
                          float(own["worst_m"])), (2.3617, -0.1681, 3.973, -0.0985))
        self.assertNotEqual(own["sharpe_report"], own["sharpe_trading_days_ffill"],
                            "report 口径 sharpe 与交易日 ffill 口径 sharpe 是两回事，不能互相顶替")
        self.assertNotEqual(round(base["cagr"]["audit"], 4), float(own["cagr"]),
                            "$25k/slip0.5 两套基准的 cagr 必须不同（982 vs 979），相同说明口径被混")

    def test_missing_reference_fails_closed(self):
        got = audit.reference_crosscheck(reference=Path("no/such/b2_acceptance/reference_results.json"),
                                         use_cache=False)
        self.assertEqual(got["status"], "not_testable")
        self.assertIn("reason", got)
        self.assertNotIn("conditions", got)


class TestScopeVerdicts(unittest.TestCase):
    """available / unsupported / not_testable 三档边界：缺数据只能降档，不能写验证通过。"""

    @classmethod
    def setUpClass(cls):
        cls.trs = audit.b2_trades()["trades"]
        cls.pairing = audit.target_contract_pairing(cls.trs)
        cls.fams = audit.theta_families()
        cls.clock = audit.clock_report()
        cls.fomc = {"n_trades_dropped_by_patch": 3,
                    "n_gated_openings_in_uncovered_window": 15}

    def _scope(self, artifacts, ref_x=None):
        return audit.scope_verdicts(families=self.fams, clock=self.clock, artifacts=artifacts,
                                    pairing=self.pairing, fomc=self.fomc,
                                    ref_x=ref_x or {"status": "available", "n_conditions": 6,
                                                    "all_match": True, "max_abs_diff": 0.0},
                                    coverage_callput={})

    def _no_minute(self, truncated=False):
        return {"workspace_scan_truncated": truncated, "n_intraday_candidates": 0,
                "n_option_quote_schema": 0, "n_option_quote_schema_iwm_spy": 0,
                "n_option_quote_schema_other_underlyings": 0, "n_underlying_bars": 0,
                "option_quote_schema_by_underlying_token": {},
                "other_underlying_option_quote_files": [], "usable_as_option_nbbo": [], "conclusion": ""}

    def test_three_tiers_present_and_no_out_of_range_status(self):
        sv = self._scope(self._no_minute())
        self.assertEqual(set(sv["counts_by_status"]), {"available", "unsupported", "not_testable"})
        self.assertTrue(all(v > 0 for v in sv["counts_by_status"].values()), sv["counts_by_status"])
        self.assertEqual(sum(sv["counts_by_status"].values()), len(sv["items"]))
        ids = [i["id"] for i in sv["items"]]
        self.assertEqual(len(ids), len(set(ids)), ids)
        self.assertTrue(all(i["status"] in ("available", "unsupported", "not_testable") for i in sv["items"]))
        self.assertEqual(set(sv["by_status"]), {"available", "unsupported", "not_testable"})

    def test_minute_verdict_unsupported_when_no_data_and_no_truncation(self):
        sv = self._scope(self._no_minute())
        minute = next(i for i in sv["items"] if i["id"] == "minute_nbbo_1545_1555")
        self.assertEqual(minute["status"], "unsupported")
        self.assertIn("15:45", minute["question"])
        self.assertIn("would_need", minute)
        eod = next(i for i in sv["items"] if i["id"] == "same_day_eod_pairing")
        self.assertEqual(eod["status"], "available")

    def test_minute_verdict_downgraded_to_not_testable_when_scan_truncated(self):
        sv = self._scope(self._no_minute(truncated=True))
        minute = next(i for i in sv["items"] if i["id"] == "minute_nbbo_1545_1555")
        self.assertEqual(minute["status"], "not_testable")
        # 配对层不因工作区扫描截断而降档（它逐腿查 data/theta 原始 EOD 文件）
        eod = next(i for i in sv["items"] if i["id"] == "same_day_eod_pairing")
        self.assertEqual(eod["status"], "available")

    def test_six_condition_entry_fails_closed_without_reference(self):
        sv = self._scope(self._no_minute(), ref_x={"status": "not_testable", "reason": "missing"})
        six = next(i for i in sv["items"] if i["id"] == "six_condition_baseline")
        self.assertEqual(six["status"], "not_testable")

    def test_no_entry_claims_verification_of_intraday_fills(self):
        sv = self._scope(self._no_minute())
        for tid in ("tradable_price_at_1550", "intraday_same_day_pairing", "stock_minute_bar_as_option_nbbo"):
            item = next(i for i in sv["items"] if i["id"] == tid)
            self.assertEqual(item["status"], "unsupported", tid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
