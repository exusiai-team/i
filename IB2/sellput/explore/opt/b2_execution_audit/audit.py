#!/usr/bin/env python
"""B2 执行/数据口径审计（离线可重跑，只读）。

回答四件事，全部给计数、文件路径与行号，缺什么直接写 unsupported / not_testable：
  1. 本地 IWM/SPY 期权文件与字段清单：有没有 15:45–15:55 的真实分钟 NBBO，还是只有 EOD；
     报告生成时点 / 最后报价时点 / 时区在本地是否可查；B2 目标合约能否在开仓日当天配对到报价。
  2. 实盘建议时钟（plan.py 15:45–15:55）与回测（g17/f18 → bt.portfolio）在
     信号、选腿、旧仓估值、新仓 sizing、到期平仓顺序上的对齐情况。
  3. 历史 FOMC 缺 2023-06-14 的只读复核（不落盘、不改 events.parquet），以及补齐后
     对交易集与六条件统一基准（父代理 b2_acceptance/reference_results.json，只读）的影响。
  4. 当前数据能做的量化：字段覆盖、时间范围、跨时钟日历、现金/风险定仓口径、盘中可复现性；
     每个冻结问题标 available / unsupported / not_testable，不允许把未知写成验证通过。

安全边界（脚本自证）：
  * 不联网：block_network() 之后任何出站解析/连接直接抛错。
  * 不触发 data.yf_daily 自动下载/重建缓存：install_local_yf() 把已加载模块里的
    yf_daily 全部换成只读本地读取器，并把替换清单写进审计结果。
  * 不写共享缓存：只读 parquet（scan/lazy）、只读 pickle、只读 b2_acceptance/reference_results.json；
    本进程唯一的写目标是 --out。缺缓存 fail closed（写进 missing_caches，不重建）。
  * sys.dont_write_bytecode = True，避免在 opt/ 下新增 .pyc。
  * 目录内另有 README.md（复现步骤/边界）与 run_log.json（自测日志），由本次交付写入，脚本不碰它们。

用法：
  PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 \
  .venv/Scripts/python.exe IB2/sellput/explore/opt/b2_execution_audit/audit.py
可选：--out <json>  --demo-day 2026-09-25  --scan-root E:/GithubProject/i  --max-scan 400
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import re
import socket
import sys
import time
import traceback
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True          # 不在 opt/ 下产生 __pycache__

HERE = Path(__file__).resolve().parent          # .../opt/b2_execution_audit
OPT = HERE.parent                               # .../opt
IB2 = OPT.parents[2]                            # .../IB2
ROOT = IB2.parent                               # .../i
if str(OPT) not in sys.path:
    sys.path.insert(0, str(OPT))
sys.path.insert(0, str(IB2 / 'download'))
from paths import THETA
from thetadl import scan_eod, _parse_name

DEFAULT_OUT = HERE / "audit.json"
ET = ZoneInfo("America/New_York")
B2_READ_PATH = ["bt.py", "chain.py", "strat.py", "books.py", "final.py", "f18_report.py", "g17_verify.py"]
B2_NOTE = ".agents/notes/rejected/feature/2026-09-28-b2-capital-granularity-and-tail-budget.md"
YF_TICKERS = ["SPY", "IWM", "^VIX", "^VIX3M", "^GSPC", "^VIX9D", "^VVIX", "^IRX"]
INTRADAY_TOKENS = ("1m", "1min", "1sec", "minute", "intraday", "tick", "quote", "second")
PRUNE_DIRS = {".git", ".venv", ".uv-cache", "node_modules", "__pycache__", ".ipynb_checkpoints"}
PATCH_FOMC_DATE = date(2023, 6, 14)        # 共同研究日历：只在内存补齐，不写 events.parquet
REFERENCE = OPT / "b2_acceptance" / "reference_results.json"   # 父代理六条件统一基准（只读）


# --------------------------------------------------------------------------- 离线护栏
class OfflineViolation(RuntimeError):
    """任何试图联网的动作都停在这里，而不是静默走网络。"""


def block_network() -> dict:
    """禁掉出站解析与连接；返回实际生效的补丁清单。"""
    def _deny(*a, **k):
        raise OfflineViolation("execution audit is offline-only: outbound network blocked")

    done = {}
    for name, obj, attr in (
        ("socket.getaddrinfo", socket, "getaddrinfo"),
        ("socket.create_connection", socket, "create_connection"),
        ("socket.socket.connect", socket.socket, "connect"),
    ):
        try:
            setattr(obj, attr, _deny)
            done[name] = "patched"
        except Exception as e:                                    # noqa: BLE001
            done[name] = f"not_patchable:{type(e).__name__}"
    return done


def local_yf_daily(ticker: str, start: str = "1990-01-01"):
    """data.yf_daily 的只读替身：只读 data/yf/*.parquet，绝不下载、绝不重建缓存。"""
    import polars as pl

    p = IB2 / "data" / "yf" / f"{ticker.replace('^', '_')}.parquet"
    if not p.exists():
        raise FileNotFoundError(f"offline: no local yf cache for {ticker} ({p}); audit never downloads")
    return pl.read_parquet(p)


_YF_ORIGINAL = None              # 第一次调用时记住 data.py 的原始 yf_daily，便于重复调用时如实报告

def install_local_yf() -> dict:
    """把 sys.modules 里所有 yf_daily 引用换成只读本地读取器（在 opt 模块 import 之后调用）。

    只改内存绑定，不改 data.py / chain.py / signals.py 等源文件；返回替换清单，
    未替换成功的模块列表必须可见（不能被当成已替换）。可重复调用（幂等）。
    """
    global _YF_ORIGINAL
    import data as data_mod

    already = data_mod.yf_daily is local_yf_daily          # 之前已经替换过（幂等重复调用）
    if _YF_ORIGINAL is None:
        _YF_ORIGINAL = data_mod.yf_daily
    holders = [name for name, mod in list(sys.modules.items())
               if mod is not None and getattr(mod, "yf_daily", None) is not None]
    patched, failed = [], []
    for name in holders:
        mod = sys.modules.get(name)
        try:
            setattr(mod, "yf_daily", local_yf_daily)
            patched.append(name)
        except Exception:                                         # noqa: BLE001
            failed.append(name)
    data_mod.yf_daily = local_yf_daily
    remaining = sorted(name for name in holders
                       if getattr(sys.modules.get(name), "yf_daily", None) is not local_yf_daily)
    return {"patched_modules": sorted(set(patched)), "unpatched_remaining": sorted(set(failed) | set(remaining)),
            "original_binding_module": getattr(_YF_ORIGINAL, "__module__", str(_YF_ORIGINAL)),
            "already_patched_at_entry": already}


# --------------------------------------------------------------------------- 小工具
def rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return p.resolve().as_posix()


def file_info(p: Path) -> dict:
    st = p.stat()
    return {"path": rel(p), "bytes": st.st_size, "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")}


def grep_line(path: Path, pattern: str) -> dict | None:
    """在文件里找正则的第一处命中，返回真实行号（找不到就返回 None，不编行号）。"""
    rx = re.compile(pattern)
    for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if rx.search(line):
            return {"file": rel(path), "line": i, "text": line.strip()[:200]}
    return None


def refs(specs: list[tuple[str, str]]) -> list[dict]:
    out = []
    for fname, pat in specs:
        p = (IB2 / "sellput" / "explore" / "opt" / fname) if not fname.startswith("IB2/") else (ROOT / fname)
        got = grep_line(p, pat)
        out.append(got if got else {"file": rel(p), "line": None, "text": f"MARKER_NOT_FOUND::{pat}"})
    return out


def parquet_meta(p: Path) -> dict:
    import pyarrow.parquet as pq

    f = pq.ParquetFile(p)
    names = f.schema_arrow.names
    types = [str(t) for t in f.schema_arrow.types]
    tz_aware = [n for n, t in zip(names, types) if "tz=" in t]
    ts_cols = [n for n, t in zip(names, types) if t.startswith("timestamp") or t.startswith("time")]
    return {"rows": f.metadata.num_rows, "row_groups": f.metadata.num_row_groups,
            "columns": names, "types": types, "timestamp_columns": ts_cols, "tz_aware": tz_aware,
            "time_resolution": "intraday" if ts_cols else "day",
            "timezone_recorded": bool(tz_aware)}


# --------------------------------------------------------------------------- 1. 文件/时钟清单
def theta_families() -> dict:
    fams = {
        "theta_callput_dte50": [THETA / s for s in ("IWM", "SPY")],
        "theta_putonly_dte45": [THETA / s for s in ("IWM", "SPY")],
    }
    patterns = {"theta_callput_dte50": "*_eod_dte50_*.parquet", "theta_putonly_dte45": "*_put_eod_dte45_*.parquet"}
    out = {}
    for fam, dirs in fams.items():
        files = sorted(f for d in dirs for f in d.glob(patterns[fam]))
        rows, metas = 0, {}
        for p in files:
            m = parquet_meta(p)
            rows += m["rows"]
            metas.setdefault(rel(p).split("/")[-1].split("_eod")[0].split("_put")[0], m)
        report_timestamps = any(m["timestamp_columns"] for m in metas.values())
        out[fam] = {
            "n_files": len(files), "total_bytes": sum(f.stat().st_size for f in files), "total_rows": rows,
            "schema_sample": metas,
            "first_file": file_info(files[0]) if files else None,
            "last_file": file_info(files[-1]) if files else None,
            "all_files_have_intraday_timestamp": False,
            "has_eod_report_timestamps": report_timestamps,
            "verdict": "eod_reports_with_timestamps" if report_timestamps else ("eod_only_day_granularity" if files else "no_files"),
        }
    return out


def date_range_of(files: list[Path]) -> dict:
    import polars as pl

    lo = hi = None
    dates = set()
    for p in files:
        d = scan_eod(p).select(pl.col("date").unique()).collect()["date"]
        if d.len() == 0:
            continue
        mn, mx = d.min(), d.max()
        lo = mn if lo is None or mn < lo else lo
        hi = mx if hi is None or mx > hi else hi
        dates |= set(d.to_list())
    return {"date_min": lo.isoformat() if lo else None, "date_max": hi.isoformat() if hi else None,
            "n_distinct_dates": len(dates), "dates": sorted(dates)}


def inventory(fams: dict) -> dict:
    per_sym = {}
    for sym in ("IWM", "SPY"):
        files = sorted((THETA / sym).glob(f"{sym}_eod_dte50_*.parquet"))
        per_sym[sym] = date_range_of(files)
        per_sym[sym]["n_files"] = len(files)
    enriched = {}
    src_max = {s: max((f.stat().st_mtime for f in (THETA / s).glob(f"{s}_eod_dte50_*.parquet")), default=float('inf'))
               for s in ("IWM", "SPY")}
    for sym in ("IWM", "SPY"):
        p = OPT / "_enriched" / f"{sym}_dte50.parquet"
        info = file_info(p)
        info["newer_than_raw_sources"] = p.stat().st_mtime > src_max[sym]
        info["used_by_b2_path"] = bool(info["newer_than_raw_sources"])   # books.enriched 命中缓存分支
        enriched[sym] = info
    yf = [file_info(IB2 / "data" / "yf" / f"{t.replace('^', '_')}.parquet") for t in YF_TICKERS]
    return {"families": fams, "per_symbol_dates": per_sym, "enriched_read_path": enriched,
            "yf_inputs": yf,
            "yf_cache_age_hours": max((time.time() - f.stat().st_mtime) / 3600
                                      for f in (IB2 / "data" / "yf").glob("*.parquet"))}


def clock_report() -> dict:
    """报告生成时点 / 最后报价时点 / 时区：本地文件里分别能查到什么。"""
    samples = []
    for p, d in ((THETA / "IWM" / "IWM_eod_dte50_202503.parquet", date(2025, 3, 10)),
                 (THETA / "SPY" / "SPY_eod_dte50_202609_partial.parquet", date(2026, 9, 25))):
        import polars as pl

        if not p.exists():                       # 抽样文件是硬编码的例子，缺了要如实记录而不是崩掉
            samples.append({"file": rel(p), "requested_date": d.isoformat(), "error": "sample_file_missing"})
            continue
        df = (pl.scan_parquet(p).filter(pl.col("created").dt.date() == d).sort("expiration", "right", "strike")
              .head(3).collect())
        samples.append({"file": rel(p), "requested_date": d.isoformat(), "n_rows_on_date": df.height,
                        "rows": df.to_dicts()})
    return {
        "local_option_fields": sorted({k for sample in samples for row in sample.get('rows', []) for k in row}),
        "report_generation_time": "stored: 原始 created 时间戳；实际值见 sample_rows，不等于盘中可成交报价时间",
        "last_quote_time": "not_stored: 无 NBBO 时点列",
        "last_trade_time": "stored: SDK 原始 last_trade 时间戳，不是 NBBO 报价时点",
        "timezone": "stored: 保留 SDK 原始 timestamp 时区，不进行下载前截断",
        "date_semantics_evidence": "date 全部为工作日且与 yf 交易日历逐日一致（见 cross_clock）",
        "sample_rows": samples,
        "refs": refs([("data.py", r'17:15 ET'), ("IB2/download/yfdata.py", r'12 \* 3600'), ("bt.py", r'17:15 ET'),
                      ("IB2/download/thetadl.py", r'pl\.col\("created"\)\.dt\.date\(\)')]),
    }


def has_option_schema(rec: dict) -> bool:
    """列名/表头里同时出现合约身份（strike 且 (right|expiration)）与双边报价（bid/ask）才算期权盘口。

    CSV 也要查表头：只按 parquet 列名判断会漏掉本地的 SPX 期权 1 分钟/tick 报价文件。
    """
    blob = " ".join(str(c).lower() for c in (rec.get("columns") or [])) + " " + str(rec.get("header") or "").lower()
    return ("strike" in blob) and ("right" in blob or "expiration" in blob) and ("bid" in blob or "ask" in blob)


def is_raw_eod(rec: dict) -> bool:
    """当前 raw EOD 路径里的 created/last_trade 不是分钟 NBBO。"""
    p = Path(rec.get('path', ''))
    p = p if p.is_absolute() else ROOT / p
    try:
        relative = p.resolve().relative_to(THETA.resolve())
    except ValueError:
        return False
    if len(relative.parts) != 2:
        return False
    sym = relative.parts[0]
    return bool(_parse_name(sym, p.stem) or (sym == 'earn' and re.fullmatch(r'.+_\d{8}', p.stem)))


def intraday_scan(root: Path, max_files: int) -> dict:
    """有界扫描：是否存在 IWM/SPY 期权分钟 NBBO。只读文件名 + parquet schema/CSV 表头。"""
    import pyarrow.parquet as pq

    hits, scanned, pruned = [], 0, 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS)
        pruned += 1
        for name in sorted(filenames):
            low = name.lower()
            if not any(tok in low for tok in INTRADAY_TOKENS):
                continue
            p = Path(dirpath) / name
            try:
                if p.stat().st_size > 400 * 1024 * 1024:
                    continue
            except OSError:
                continue
            scanned += 1
            if scanned > max_files:
                return {"truncated": True, "scanned_name_hits": scanned, "dirs_walked": pruned, "hits": hits}
            rec = {"path": rel(p), "bytes": p.stat().st_size}
            try:
                if p.suffix == ".parquet":
                    f = pq.ParquetFile(p)
                    rec["columns"] = f.schema_arrow.names
                    rec["has_timestamp"] = any(str(t).startswith("timestamp") for t in f.schema_arrow.types)
                    rec["rows"] = f.metadata.num_rows
                elif p.suffix in (".csv", ".txt"):
                    with open(p, "r", encoding="utf-8", errors="replace") as fh:
                        head = [next(fh, "") for _ in range(2)]
                    rec["header"] = [h.strip()[:300] for h in head]
                    rec["has_timestamp"] = any(t in (head[0] if head else "") for t in ("ts", "time", "date"))
                else:
                    continue
            except Exception as e:                                # noqa: BLE001
                rec["error"] = f"{type(e).__name__}: {e}"
            rec["option_schema"] = has_option_schema(rec)
            hits.append(rec)
    tokens = {name: sum(1 for h in hits if name.lower() in h["path"].lower()) for name in ("IWM", "SPY", "QQQ", "SPX", "SOXL")}
    option_like = [h for h in hits if h.get("option_schema")]
    named_iwm_spy = [h for h in hits if any(t in h["path"].lower() for t in ("iwm", "spy"))]
    iwm_spy_option = [h for h in option_like if any(t in h["path"].lower() for t in ("iwm", "spy"))]
    other_option = [h for h in option_like if h not in iwm_spy_option]
    return {"truncated": False, "scanned_name_hits": scanned, "dirs_walked": pruned, "hits": hits,
            "name_token_counts": tokens, "option_like_intraday_files": option_like,
            "n_option_like_intraday_files": len(option_like),
            "option_like_by_underlying": {"iwm_spy": [h["path"] for h in iwm_spy_option],
                                          "other_underlyings": [h["path"] for h in other_option]},
            "option_like_other_underlying_bytes": sum(h["bytes"] for h in other_option),
            "iwm_spy_named_intraday_files": named_iwm_spy,
            "iwm_spy_option_like_intraday_files": iwm_spy_option}


def data_dir_timestamp_scan(root: Path | None = None) -> dict:
    """枚举 root（默认 data/）下每个 parquet/csv 的 schema：列出带时间戳列的文件。

    只看 metadata / 第一行表头，不加载数据；比按文件名猜更硬：任何带 ts 列的期权文件都会现形。
    """
    import pyarrow.parquet as pq

    root = Path(root) if root is not None else IB2 / "data"
    n_files, ts_files = 0, []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".parquet", ".csv"):
            continue
        n_files += 1
        rec = {"path": rel(p)}
        try:
            if p.suffix.lower() == ".parquet":
                f = pq.ParquetFile(p)
                cols = f.schema_arrow.names
                types = [str(t) for t in f.schema_arrow.types]
                rec.update({"columns": cols, "rows": f.metadata.num_rows,
                            "timestamp_columns": [n for n, t in zip(cols, types)
                                                  if t.startswith("timestamp") or t.startswith("time")]})
            else:
                with open(p, "r", encoding="utf-8", errors="replace") as fh:
                    rec["header"] = fh.readline().strip()[:300]
                low = str(rec["header"]).lower()
                rec["timestamp_columns"] = [t for t in ("ts", "time", "timestamp", "date") if t in low]
        except Exception as e:                                # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        if rec.get("timestamp_columns"):
            ts_files.append(rec)
    option_like = [r for r in ts_files if has_option_schema(r) and not is_raw_eod(r)]
    return {"root": rel(root), "n_files": n_files, "n_with_timestamp_column": len(ts_files),
            "timestamp_files": ts_files, "option_like_with_timestamp": option_like,
            "eod_report_timestamp_files": [r for r in ts_files if is_raw_eod(r)],
            "iwm_spy_with_timestamp": [r["path"] for r in ts_files if not is_raw_eod(r)
                                       if any(t in r["path"].lower() for t in ("iwm", "spy"))],
            "note": "原始 EOD 的 created/last_trade 单列为报告时间戳，不当作盘中 NBBO；其余候选看 parquet schema 或 csv 表头"}

# --------------------------------------------------------------------------- 4a. 字段覆盖（lazy，逐文件）
def coverage(files: list[Path]) -> dict:
    import polars as pl

    tot = {}
    per_file = []
    for p in files:
        lf = pl.scan_parquet(p)
        ag = lf.select([
            pl.len().alias("rows"),
            (pl.col("ask") <= 0).sum().alias("ask_le0"),
            (pl.col("ask").is_null()).sum().alias("ask_null"),
            (pl.col("bid") <= 0).sum().alias("bid_le0"),
            (pl.col("bid").is_null()).sum().alias("bid_null"),
            (pl.col("ask") <= pl.col("bid")).sum().alias("crossed_or_locked"),
            (pl.col("volume") == 0).sum().alias("volume_0"),
            (pl.col("bid_size") == 0).sum().alias("bid_size_0"),
            (pl.col("ask_size") == 0).sum().alias("ask_size_0"),
            (pl.col("close") <= 0).sum().alias("close_le0"),
            pl.col("expiration").n_unique().alias("n_exp"),
        ]).collect()
        row = ag.row(0, named=True)
        per_file.append({"file": rel(p), **row})          # n_exp 是这个文件的行权价个数，不参与跨文件求和
        for k, v in row.items():
            if k != "n_exp":
                tot[k] = tot.get(k, 0) + v
    n = max(tot.get("rows", 0), 1)
    return {"n_files": len(files), "totals": tot,
            "shares": {k: round(v / n, 6) for k, v in tot.items() if k != "rows"},
            "per_file": per_file}


def coverage_enriched(sym: str) -> dict:
    """加工链（_enriched）的可用性：Null 与 NaN 分开数（delta/iv 用 NaN 表示算不出，不是 Null）。"""
    import polars as pl

    p = OPT / "_enriched" / f"{sym}_dte50.parquet"
    ag = pl.scan_parquet(p).select([
        pl.len().alias("rows"),
        pl.col("delta").is_null().sum().alias("delta_null"),
        pl.col("delta").is_nan().sum().alias("delta_nan"),
        pl.col("iv").is_null().sum().alias("iv_null"),
        pl.col("iv").is_nan().sum().alias("iv_nan"),
        pl.col("F").is_null().sum().alias("F_null"),
        pl.col("F").is_nan().sum().alias("F_nan"),
        (pl.col("bid") <= 0).sum().alias("bid_le0"),
        (pl.col("ask") <= 0).sum().alias("ask_le0"),
        pl.col("date").n_unique().alias("n_dates"),
        pl.col("expiration").n_unique().alias("n_exp"),
        pl.col("strike").n_unique().alias("n_strike")]).collect().row(0, named=True)
    return {"file": rel(p), **ag,
            "note": "delta/iv/F 不可解的合约写成 NaN（不是 Null）；B2 开仓日短腿的 delta 覆盖见 counts.delta_tolerance"}


def column_usage() -> dict:
    """B2 读路径消费哪些原始列、哪些列文件里有但引擎从不读（用 bt.COLS 与 pl.col 证据，不靠记忆）。"""
    import bt

    raw = ["date", "expiration", "right", "strike", "bid", "ask", "close", "volume", "bid_size", "ask_size"]
    projected = [c for c in bt.COLS if c in raw]          # books.enriched(columns=bt.COLS) 是引擎的实际投影
    hits = {}
    for col in raw:
        pat = rf'pl\.col\("{re.escape(col)}"\)'
        found = []
        for fname in B2_READ_PATH:
            got = grep_line(OPT / fname, pat)
            if got:
                found.append(got)
        hits[col] = found
    return {"raw_columns_in_file": raw,
            "raw_columns_projected_by_bt_COLS": projected,
            "raw_columns_never_read_by_engine": [c for c in raw if c not in projected],
            "pl_col_hits": {k: v for k, v in hits.items() if v},
            "grep_pattern": 'pl.col("X")：只认真正的列引用，不匹配字典键/局部变量（例如 bt.py 的局部 close 数组）',
            "read_path_files": B2_READ_PATH}


_RANGE_CACHE: dict[str, dict] = {}


def cached_range(sym: str) -> dict:
    """按标的缓存 date_range_of，避免同一批 lazy scan 跑三四遍。"""
    if sym not in _RANGE_CACHE:
        _RANGE_CACHE[sym] = date_range_of(sorted((THETA / sym).glob(f"{sym}_eod_dte50_*.parquet")))
    return _RANGE_CACHE[sym]


def cached_yf(ticker: str) -> dict:
    key = f"yf:{ticker}"
    if key not in _RANGE_CACHE:
        d = local_yf_daily(ticker)
        _RANGE_CACHE[key] = dict(zip(d["date"].to_list(), d["close"].to_list()))
    return _RANGE_CACHE[key]


# --------------------------------------------------------------------------- 2. 时钟对齐
def alignment() -> dict:
    rows = [
        {"id": "signal_vix",
         "live": "15:45–15:55 用『当时的 VIX / VIX3M』（README.md:215 指定 plan.py 的实盘调用方式）",
         "backtest": "开仓日同一天『收盘』VIX（signals.spx_signals 取 yf 日线 close），周五流另用同日收盘 VIX/VIX3M < 1",
         "refs": refs([("plan.py", r'15:45–15:55'), ("plan.py", r'vix3m'), ("final.py", r'wd\{_k\}_vix30'),
                       ("signals.py", r'def spx_signals')]),
         "status": "divergent",
         "note": "plan.replay 走的是 yf 当日收盘 VIX/VIX3M，与回测同源；那条路径可复现但不能证明 15:45 可得。"
                 "15:45 的 VIX 报价本地没有，无法量化差异。"},
        {"id": "leg_selection",
         "live": "真盘口 delta 反解 + |Δ| 容差 0.08，F 用同一快照反推；长腿 = 短腿 − 宽度×F 取不高于目标最近行权价",
         "backtest": "EOD 盘口同一套（by_delta/by_strike side='out'），但没有 0.08 容差",
         "refs": refs([("plan.py", r'abs\(abs\(s\["delta"\]\) - delta\) > 0\.08'), ("plan.py", r'width \* s\["F"\]'),
                       ("strat.py", r'def vertical'), ("bt.py", r'def by_delta'), ("strategy.py", r'def backtest_spec')]),
         "status": "mixed",
         "note": "同一套规则，差异在容差与输入盘口时刻。容差用 counts.delta_tolerance 量化。"},
        {"id": "old_position_valuation",
         "live": "把券商实时持仓（含 float P&L）交给 plan()，room 用 p['max_loss']×qty 静态占用",
         "backtest": "bt.portfolio 用开仓时引擎算出的 tr.risk 静态占用，风险不随行情重估",
         "refs": refs([("plan.py", r'MAX_UTIL \* equity - sum'), ("bt.py", r'used = sum\(u \* tr\.risk'),
                       ("bt.py", r'room = max_util \* eq - used')]),
         "status": "aligned_in_form",
         "note": "两边都是静态最大亏损占用，不按 MTM 重估；但 live 的 max_loss 由人工传入，没有与引擎口径的对账步骤。"},
        {"id": "equity_used_for_sizing",
         "live": "15:45–15:55 的账户权益（含当日已实现/浮动，含当日旧仓损益）",
         "backtest": "当日旧仓损益入账前、也就是上一日的权益（eq 在开仓循环之后才 += day_pnl）",
         "refs": refs([("bt.py", r'u = risk_frac \* tr\.info'), ("bt.py", r'eq_prev = eq'), ("bt.py", r'eq \+= day_pnl'),
                       ("bt.py", r'def portfolio')]),
         "status": "divergent",
         "note": "差异方向不确定，量级由父代理笔记的敏感性行持有（236.70%/ −18.62% vs 236.17%/ −16.81%）。"
                 "本条只给受影响票数 counts.equity_timing。"},
        {"id": "expiry_close_order",
         "live": "到期日 15:50–15:55，现价在两行权价之间或离短腿 <0.25% 则只买回短腿（付价差+佣金）；两腿同侧任其作废 / 行权对冲",
         "backtest": "持有到期按结算价内在价值，零滑点零佣金、无指派/未平仓处理",
         "refs": refs([("plan.py", r'"short"\] \* \(1 \+ EXPIRY_BAND\)'), ("plan.py", r'close_before_expiry'),
                       ("bt.py", r'final = val \* self\.mult')]),
         "status": "divergent",
         "note": "回测把『收盘前整组平』当成免费，量级见 counts.expiry_close。"},
        {"id": "take_profit_fill",
         "live": "开仓后挂 GTC 限价回购单，价格 = 开仓权利金 ×(1−tp)，盘中触及即成交",
         "backtest": "按当日收盘 mid∓slip 判断是否触发，并在同一天的收盘价成交",
         "refs": refs([("bt.py", r'close\[k\] - fee - mark\[k - 1\]'), ("bt.py", r'tp is not None and gain >= tp'),
                       ("plan.py", r'take_profit'), ("strategy.py", r'tp: float')]),
         "status": "not_verifiable",
         "note": "触发日与成交价都需要盘中盘口；只能给收盘口径下的成交价比限价好多少（counts.tp_limit）。"},
        {"id": "settlement_source",
         "live": "到期按券商结算/指派结果",
         "backtest": "books.settle_prices 取 yf 日线 close 当结算价",
         "refs": refs([("books.py", r'def settle_prices'), ("IB2/download/yfdata.py", r'def yf_daily')]),
         "status": "divergent",
         "note": "yf 缓存 >12h 会被 yf_daily 自动重下（data.py 的 12*3600 分支），是回测里唯一会被静默改写的输入。"},
    ]
    return {"rows": rows,
            "live_entry_point": refs([("plan.py", r'^def plan'), ("IB2/sellput/README.md", r'15:45–15:55')]),
            "backtest_entry_point": refs([("g17_verify.py", r'def run'), ("f18_report.py", r'portfolio\(')])}


# --------------------------------------------------------------------------- 3. FOMC 只读复核
def fomc_audit(trs_all: list[dict]) -> dict:
    import polars as pl
    from strategy import STREAMS, fomc_ok

    ev_path = OPT.parent / "events.parquet"
    ev = pl.read_parquet(ev_path)
    fomc = sorted(ev.filter(pl.col("kind") == "FOMC")["d"].to_list())
    kinds = sorted(set(ev["kind"].to_list()))
    target = date(2023, 6, 14)
    fmin = min(fomc) if fomc else None
    patch = frozenset(fomc) | {target}
    dropped, gated_open_in_gap = [], 0
    for x in trs_all:
        s = STREAMS[x["stream"]]
        t0, E = date.fromisoformat(x["t0"]), date.fromisoformat(x["exp"])
        if not s.fomc_gate:
            continue
        # 现行事件源最早 FOMC 是 fomc_min；此之前开仓的持有期在日历上是"盲区"（没有已知决议日可挡）
        if fmin is not None and t0 < fmin and fomc_ok(s, t0, E):
            gated_open_in_gap += 1
        if t0 < target <= E and any(t0 < d <= E for d in patch):
            # 该笔在当前事件源下开出来了，但补齐 2023-06-14 后落在被挡掉的持有期里
            dropped.append({"stream": x["stream"], "t0": x["t0"], "E": x["exp"],
                            "would_be_blocked_when": target.isoformat(), "gate_active_now": fomc_ok(s, t0, E)})
    return {
        "events_path": rel(ev_path), "kinds": kinds, "n_fomc": len(fomc),
        "fomc_min": min(fomc).isoformat() if fomc else None, "fomc_max": max(fomc).isoformat() if fomc else None,
        "has_2023_06_14": target in fomc,
        "replay_start": "2023-06-01", "first_fomc_after_replay_start": fmin.isoformat() if fmin else None,
        "calendar_blind_window": f"2023-06-01 .. {fmin.isoformat()}" if fmin else None,
        "in_memory_patch_only": {"date": target.isoformat(), "source": "父代理已按美联储官方公告确认（本审计不联网复核）",
                                 "written_to_disk": False},
        "n_gated_openings_in_uncovered_window_note": "t0 < fomc_min 且现行 gate 放行的多天流笔数（日历盲区里的开仓）",
        "trades_dropped_by_patch": dropped, "n_trades_dropped_by_patch": len(dropped),
        "n_gated_openings_in_uncovered_window": gated_open_in_gap,
    }


# --------------------------------------------------------------------------- 4b. 交易集与量化
def b2_trades_for(slip: float = 0.5, patch_fomc: bool = False) -> dict:
    """用 out/trades 的引擎缓存复现 B2 交易集（只读，不写缓存）。

    过滤条件与 f18_report / g17_verify / 父代理 b2_acceptance/reference.py 完全一致：
    final.ENTRY[wd*_vix30(_ts1)] + strategy.fomc_ok。
    patch_fomc=True 时把 2023-06-14（本地 events.parquet 缺失、父代理已按美联储公告确认）
    并入内存中的 FOMC 集合，等价于 strategy._FOMC | {2023-06-14}，但不改模块状态、不落盘。
    """
    import strategy
    from final import ENTRY, _key, _sig

    fomc = strategy.fomc_days() | ({PATCH_FOMC_DATE} if patch_fomc else frozenset())
    trs, missing, per_stream = [], [], {}
    for name, rf in strategy.TIERS["B2"].items():
        s = strategy.STREAMS[name]
        sp = strategy.backtest_spec(s)
        cfg = sp["cfg"]
        k = _key({**cfg, "slip": slip})            # final.gen_trades 的缓存键口径：cfg + slip
        p = OPT / "out" / "trades" / f"{cfg['sym']}_{k}.pkl"
        if not p.exists():                         # 缺缓存 fail closed：只记 missing，不重建
            missing.append({"stream": name, "slip": slip, "expected": rel(p)})
            continue
        allts = pickle.loads(p.read_bytes())
        sig = _sig()
        f = ENTRY[sp["entry"]]
        pre = [x for x in allts if x.t0 in sig and f(sig[x.t0])]
        if patch_fomc:
            ts = [x for x in pre if not (s.fomc_gate and any(x.t0 < d <= x.legs[0].exp for d in fomc))]
        else:
            ts = [x for x in pre if strategy.fomc_ok(s, x.t0, x.legs[0].exp)]
        for x in ts:
            x.info = {"w": rf / 0.1, "stream": name, "sym": s.sym, "delta": s.delta, "width": s.width, "tp": s.tp}
        trs += ts
        per_stream[name] = {"cache": rel(p),
                            "n_cached": len(allts), "n_after_entry": len(pre), "n_after_fomc_gate": len(ts),
                            "first_t0": min((x.t0 for x in ts), default=None) and min(x.t0 for x in ts).isoformat(),
                            "last_t0": max((x.t0 for x in ts), default=None) and max(x.t0 for x in ts).isoformat()}
    return {"trades": trs, "missing_caches": missing, "per_stream": per_stream, "slip": slip,
            "patch_fomc": patch_fomc, "n_fomc_patched_days": len(fomc)}


def b2_trades() -> dict:
    """现行口径（slip 0.5、磁盘事件日历）下的 B2 交易集；冻结的比较基准。"""
    return b2_trades_for(0.5, False)


def portfolio_repro(trs: list) -> dict:
    """与 f18_report 同口径：$25k、整数张、无利息、slip 0.5、max_util 1.0。只读内存运算。"""
    import polars as pl
    from bt import portfolio, stats

    cal = sorted({d for x in trs for d in x.dates})
    eq, done = portfolio(trs, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=25_000)
    eqs = eq.with_columns(pl.col("equity") / 25_000)
    s = stats(eqs)
    cal_yf = local_yf_daily("SPY")["date"]
    full = (pl.DataFrame({"date": cal_yf})
            .filter((pl.col("date") >= eq["date"][0]) & (pl.col("date") <= eq["date"][-1]))
            .join(eq.select("date", "equity"), on="date", how="left")
            .with_columns(pl.col("equity").forward_fill()))
    s_full = stats(full)
    return {"cagr": s.get("cagr"), "maxdd": s.get("maxdd"), "sharpe_event_days": s.get("sharpe"),
            "worst_m": s.get("worst_m"),
            "sharpe_trading_days_ffill": s_full.get("sharpe"),
            "n_event_days": eq.height, "n_yf_trading_days_in_range": full.height,
            "n_sized_tickets": sum(1 for _, u in done if u > 0),
            "done": done, "cal": cal}


def counts(trs: list, done: list, cal: list) -> dict:
    """量化：容差、到期平仓、止盈价差、跨时钟日历、资金口径。"""
    import polars as pl

    out: dict = {}
    # --- 跨时钟日历
    yf_dates = set(cached_yf("SPY"))
    iwm_dates = set(cached_range("IWM")["dates"])
    spy_dates = set(cached_range("SPY")["dates"])
    lo = min(x.t0 for x in trs)
    hi = max(max(x.dates) for x in trs)
    yf_win = {d for d in yf_dates if lo <= d <= hi}
    trade_days = {d for x in trs for d in x.dates}
    out["cross_clock"] = {
        "iwm_option_dates": len(iwm_dates), "spy_option_dates": len(spy_dates),
        "option_dates_only_in_iwm": sorted(str(d) for d in iwm_dates - spy_dates)[:20],
        "option_dates_only_in_spy": sorted(str(d) for d in spy_dates - iwm_dates)[:20],
        "yf_trading_days_in_trade_range": len(yf_win),
        "trade_event_days": len(trade_days),
        "yf_days_without_equity_row": len(yf_win - trade_days),
        "yf_days_not_in_option_calendar": sorted(str(d) for d in yf_win - spy_dates)[:20],
        "option_days_not_in_yf": sorted(str(d) for d in (spy_dates & {d for d in spy_dates if lo <= d <= hi}) - yf_dates)[:20],
        "n_option_files": {"IWM": len(list((THETA / "IWM").glob("IWM_eod_dte50_*.parquet"))),
                           "SPY": len(list((THETA / "SPY").glob("SPY_eod_dte50_*.parquet")))},
    }
    # --- 到期日：本地 yf 结算价是否存在
    missing_settle = []
    settle = {s: cached_yf(s) for s in ("IWM", "SPY")}
    for x in trs:
        if x.legs[0].exp not in settle[x.info["sym"]]:
            missing_settle.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "E": x.legs[0].exp.isoformat()})
    out["settle_join"] = {"missing_settle_rows": missing_settle, "n_missing": len(missing_settle),
                          "source": "data/yf/{SPY,IWM}.parquet close"}
    # --- 限价/容差代理：开仓日短腿 |delta| 与目标差（有界 lazy scan + 4 列 join）
    keys = [{"date": x.t0, "expiration": x.legs[0].exp, "right": "P", "strike": float(x.legs[0].strike),
             "stream": x.info["stream"]} for x in trs]
    kdf = pl.DataFrame(keys).unique(subset=["date", "expiration", "right", "strike"])
    want_dates = sorted({k["date"] for k in keys})
    looked: dict[str, dict] = {}
    for sym in ("IWM", "SPY"):
        want = kdf.filter(pl.col("date").is_in(want_dates))
        p = OPT / "_enriched" / f"{sym}_dte50.parquet"
        got = (pl.scan_parquet(p).select(["date", "expiration", "right", "strike", "delta", "F", "bid", "ask"])
               .filter(pl.col("date").is_in(want_dates))
               .collect()
               .join(want, on=["date", "expiration", "right", "strike"], how="inner"))
        looked[sym] = {(r["date"], r["expiration"], r["right"], float(r["strike"])): r
                       for r in got.iter_rows(named=True)}
    delta_gap, f_margin, n_lookup_miss, n_delta_nan = [], [], [], []
    for x in trs:
        key = (x.t0, x.legs[0].exp, "P", float(x.legs[0].strike))
        got = looked[x.info["sym"]].get(key)
        if got is None:
            n_lookup_miss.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "E": x.legs[0].exp.isoformat(),
                                  "K_short": float(x.legs[0].strike)})
            continue
        d = got["delta"]
        if d is None or d != d:                     # NaN = 该合约算不出 delta（F 缺失），不是跳过
            n_delta_nan.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "E": x.legs[0].exp.isoformat(),
                                "K_short": float(x.legs[0].strike), "short_delta": d,
                                "F": got["F"] if got["F"] == got["F"] else None})
            continue
        gap = abs(abs(d) - x.info["delta"])
        delta_gap.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "E": x.legs[0].exp.isoformat(),
                          "K_short": float(x.legs[0].strike), "short_delta": d, "target": x.info["delta"], "gap": gap,
                          "plan_would_skip": bool(gap > 0.08)})
        if got["F"] is not None and got["F"] == got["F"]:
            kml = x.legs[1].strike
            target = float(x.legs[0].strike) - x.info["width"] * float(got["F"])
            f_margin.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "F": float(got["F"]),
                             "margin_to_grid": abs(float(kml) - target),
                             "flip_bound": x.info["width"] * float(got["F"]) * 0.003})
    n_gap = sum(1 for r in delta_gap if r["plan_would_skip"])
    out["delta_tolerance"] = {
        "n_trades": len(trs), "n_checked": len(delta_gap), "n_plan_would_skip_by_0.08": n_gap,
        "n_open_day_rows_not_found_in_enriched": len(n_lookup_miss),
        "n_open_day_rows_delta_nan": len(n_delta_nan),
        "lookup_misses": n_lookup_miss[:10], "delta_nan_rows": n_delta_nan[:10],
        "examples": [r for r in delta_gap if r["plan_would_skip"]][:5],
        "rows": delta_gap,
        "note": "plan 会用 15:45 的活链重新选最近的 |delta|；这里是 EOD 口径下的代理（用回测实际持有行权价的 EOD delta），"
                "只说明『按收盘链重选』会不会因 0.08 容差被跳过，不等于实盘一定会跳过。"}
    out["width_grid_margin"] = {
        "n": len(f_margin),
        "n_margin_lt_0.05_strike": sum(1 for r in f_margin if r["margin_to_grid"] < 0.05),
        "min_margin": min((r["margin_to_grid"] for r in f_margin), default=None),
        "note": "长腿取 grid 最近且不高过目标；margin 小到 F 变化 0.3% 就会翻行权价。"}
    # --- 到期平仓（plan 的 close_before_expiry vs 回测免费到期）
    from strategy import EXPIRY_BAND, STREAMS
    exp_rows = []
    for x in trs:
        s = STREAMS[x.info["stream"]]
        if s.tp is not None:
            continue
        E = x.legs[0].exp
        S = settle[x.info["sym"]].get(E)
        if S is None:
            continue
        Ks, Kl = float(x.legs[0].strike), float(x.legs[1].strike)
        S = float(S)
        exp_rows.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "E": E.isoformat(),
                         "K_short": Ks, "K_long": Kl, "settle_close": S,
                         "plan_close_before_expiry": Kl < S < Ks * (1 + EXPIRY_BAND),
                         "intrinsic_per_contract": (max(Ks - S, 0.0) - max(Kl - S, 0.0)) * 100})
    n_close = sum(1 for r in exp_rows if r["plan_close_before_expiry"])
    inter = sorted(r["intrinsic_per_contract"] for r in exp_rows if r["plan_close_before_expiry"])
    out["expiry_close"] = {
        "n_hold_to_expiry_trades": len(exp_rows), "n_plan_would_close_before_expiry": n_close,
        "share": round(n_close / max(len(exp_rows), 1), 4),
        "median_intrinsic_per_contract": inter[len(inter) // 2] if inter else None,
        "fees_unmodelled_per_contract": 0.65,
        "examples": sorted([r for r in exp_rows if r["plan_close_before_expiry"]],
                           key=lambda r: r["intrinsic_per_contract"])[:5],
        "note": "S 用 yf 不复权收盘代替 plan 里的 F 代理（有界近似）；回测把这些笔按内在价值零成本结算。"}
    # --- 止盈成交价 vs GTC 限价（用 pnl 反解 exit 价，逐个校验触发条件）
    tp_rows, bad = [], []
    for x in trs:
        if x.exit != "tp":
            continue
        tp = x.info["tp"]
        fee = 0.65 * sum(abs(l.qty) for l in x.legs)
        close_k = float(x.total + x.cost0 + 2 * fee)
        debit, limit = -close_k, float((-x.cost0) * (1 - tp))
        if debit > limit + 1e-6:
            bad.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "debit": round(debit, 4), "limit": round(limit, 4)})
        tp_rows.append({"stream": x.info["stream"], "t0": x.t0.isoformat(), "exit_date": x.dates[-1].isoformat(),
                        "n_pnl_steps": len(x.pnl), "credit_per_contract": round(-x.cost0, 4),
                        "gtc_limit": round(limit, 4), "booked_debit": round(debit, 4),
                        "better_than_limit": round(limit - debit, 4)})
    better = sorted(r["better_than_limit"] for r in tp_rows)
    out["tp_limit"] = {
        "n_tp_exits": len(tp_rows),
        "trigger_violations": bad,
        "median_better_than_limit_per_contract": better[len(better) // 2] if better else None,
        "min_better_than_limit_per_contract": better[0] if better else None,
        "max_better_than_limit_per_contract": better[-1] if better else None,
        "rows": tp_rows,
        "note": "回测在触发日按收盘 mid∓slip 记账；GTC 限价单会在盘中首次触及成交，成交日与成交价都无法用 EOD 验证。"}
    # --- 资金口径：同日开新仓 vs 同日旧仓退出
    by_open = {}
    exits = {}
    for x, u in done:
        if u <= 0:
            continue
        by_open.setdefault(x.t0, []).append(x)
        exits.setdefault(x.dates[-1], []).append(x)
    both = sorted(set(by_open) & set(exits))
    exposed = sum(len(by_open[d]) for d in both)
    out["equity_timing"] = {
        "n_sized_tickets": sum(len(v) for v in by_open.values()),
        "n_days_with_open_and_exit": len(both),
        "n_open_tickets_on_those_days": exposed,
        "share_of_tickets": round(exposed / max(sum(len(v) for v in by_open.values()), 1), 4),
        "examples": [{"date": d.isoformat(), "opened": [x.info["stream"] for x in by_open[d]],
                      "exited": [x.info["stream"] for x in exits[d]]} for d in both[:5]],
        "note": "回测按上一日权益 sizing；plan 用 15:45–15:55 的权益（已含这些同日退出的损益）。只是暴露计数，不是收益差。"}
    return out


# --------------------------------------------------------------------------- 4c. 六条件统一基准（只读父代理 b2_acceptance/）
_REF_CACHE: dict = {}


def reference_crosscheck(reference: Path = REFERENCE, use_cache: bool = True) -> dict:
    """复现父代理 b2_acceptance/reference_results.json 的六条件统一基准（FOMC 2023-06-14 只在内存）。

    口径与父代理 reference.py 逐项一致：cal 取未补齐日历的交易集；补齐 2023-06-14 后重开一笔一笔过滤；
    portfolio(0.1, max_util=1.0, cash_rate=None, integer_notional=capital)；
    指标用 g_lib.report（cagr/dd/sharpe/worst_m）+ bt.stats(SPY 全交易日 ffill) 的 sharpe_full。
    缺父代理基准 -> status=not_testable（不重建、不猜数）。
    """
    import polars as pl
    from bt import portfolio, stats
    from g_lib import report

    key = rel(reference) if reference.exists() else f"{rel(reference)}::absent"
    if use_cache and key in _REF_CACHE:
        return _REF_CACHE[key]
    if not reference.exists():
        got = {"status": "not_testable", "reference": rel(reference),
               "reason": "父代理六条件基准文件不存在（只读输入缺失，本审计不重建）"}
        _REF_CACHE[key] = got
        return got
    ref = json.loads(reference.read_text(encoding="utf-8"))
    conds = ref.get("results") or []
    if not conds:
        got = {"status": "not_testable", "reference": rel(reference),
               "reason": "reference_results.json 里没有 results 数组"}
        _REF_CACHE[key] = got
        return got
    metrics = ("cagr", "dd", "sharpe", "worst_m", "sharpe_full")
    full_cal = local_yf_daily("SPY")["date"]

    def _measure(trades: list, cal: list, cap: int) -> tuple[dict, int]:
        """两套基准共用同一测量函数（portfolio(0.1, max_util=1.0, cash_rate=None, integer_notional=cap)），
        只换交易集/日历，避免因口径漂移产生"看起来能比"的差值。"""
        eq, done = portfolio(trades, cal, 0.1, max_util=1.0, cash_rate=None, integer_notional=cap)
        r = report(eq.with_columns(pl.col("equity") / cap))
        filled = (pl.DataFrame({"date": full_cal})
                  .filter((pl.col("date") >= cal[0]) & (pl.col("date") <= cal[-1]))
                  .join(eq.select("date", "equity"), on="date", how="left")
                  .with_columns(pl.col("equity").forward_fill()))
        return {"cagr": r["cagr"], "dd": r["dd"], "sharpe": r["sharpe"], "worst_m": r["worst_m"],
                "sharpe_full": stats(filled)["sharpe"]}, len(done)

    rows, diffs = [], []
    for slip in sorted({float(c["slip"]) for c in conds}):
        unp = b2_trades_for(slip, False)
        pat = b2_trades_for(slip, True)
        cal = sorted({d for x in unp["trades"] for d in x.dates})
        for cap in sorted({int(c["capital"]) for c in conds}):
            want = next((c for c in conds if int(c["capital"]) == cap and float(c["slip"]) == slip), None)
            row: dict = {"capital": cap, "slip": slip, "n_unpatched": len(unp["trades"]), "n_patched": len(pat["trades"]),
                         "cal_start": cal[0].isoformat() if cal else None, "cal_end": cal[-1].isoformat() if cal else None,
                         "missing_caches": unp["missing_caches"] + pat["missing_caches"]}
            if want is None:
                row["status"] = "not_in_reference"
                rows.append(row)
                continue
            mine, n_done = _measure(pat["trades"], cal, cap)
            for m in metrics:
                d = abs(float(mine[m]) - float(want[m]))
                diffs.append(d)
                row[m] = {"audit": mine[m], "reference": want[m], "abs_diff": d, "match": d <= 1e-9,
                          "basis": "unified_baseline_calendar_patch_2023_06_14"}
            row["n_done"] = n_done
            row["trades"] = {"audit": n_done, "reference": want.get("trades"),
                             "match": n_done == want.get("trades")}
            row["status"] = "reproduced" if (all(row[m]["match"] for m in metrics) and row["trades"]["match"]) \
                else "mismatch"
            row["basis"] = "unified_baseline_calendar_patch_2023_06_14"
            own, own_done = _measure(unp["trades"], cal, cap)       # 与笔记同口径：不补 2023-06-14
            row["own_calendar_baseline"] = {
                "basis": "own_calendar_no_fomc_patch", "n_trade_set": len(unp["trades"]), "n_done": own_done,
                "cagr": own["cagr"], "maxdd": own["dd"], "worst_m": own["worst_m"],
                "sharpe_report": own["sharpe"], "sharpe_trading_days_ffill": own["sharpe_full"],
                "rounded": {"cagr": round(own["cagr"], 4), "maxdd": round(own["dd"], 4),
                            "sharpe_report": round(own["sharpe"], 3),
                            "sharpe_trading_days_ffill": round(own["sharpe_full"], 3),
                            "worst_m": round(own["worst_m"], 4)},
                "source": B2_NOTE +
                          "（$25k 那一行 cagr 2.3617 / maxdd -0.1681 / sharpe 3.973 / worst_m -0.0985；"
                          "笔记的 sharpe 是交易日 ffill 口径，不是 g_lib.report 的 sharpe）",
                "not_comparable_with": "unified_baseline_calendar_patch_2023_06_14（样本数 982 vs 979）",
            }
            rows.append(row)
    got = {"status": "available", "reference": rel(reference), "reference_file": file_info(reference),
           "reference_owner": ref.get("owner"), "reference_calendar_patch": ref.get("calendar_patch"),
           "conditions": rows, "n_conditions": len(rows),
           "all_match": bool(rows) and all(r.get("status") == "reproduced" for r in rows),
           "max_abs_diff": max(diffs) if diffs else None,
           "basis": {
               "unified_baseline": {
                   "id": "unified_baseline_calendar_patch_2023_06_14",
                   "label": "统一基准（内存补齐 FOMC 2023-06-14 后）",
                   "calendar_patch": ref.get("calendar_patch"),
                   "n_trade_set": sorted({r["n_patched"] for r in rows}),
                   "source": "父代理 " + rel(reference) + "（只读；本审计不重建）",
                   "used_for": "conditions[] 里 audit vs reference 的逐项对比与 all_match"},
               "own_calendar_baseline": {
                   "id": "own_calendar_no_fomc_patch",
                   "label": "本审计原日历基准（不补 2023-06-14，与笔记参考数字同口径）",
                   "calendar_patch": [], "n_trade_set": sorted({r["n_unpatched"] for r in rows}),
                   "source": B2_NOTE +
                             "（cagr 2.3617 / maxdd -0.1681 / sharpe 3.973 / worst_m -0.0985，仅 $25k）",
                   "used_for": "conditions[].own_calendar_baseline，仅并列展示"},
               "rule": "两套日历样本数不同（unpatched 982 vs patched 979），禁止跨基准相减或替换："
                       "统一基准的数字只能与 reference_results.json 比，原日历数字只能与笔记比。"},
           "note": "复现只用父代理缓存 + 既有引擎；2023-06-14 只进入内存 FOMC 集合，n_unpatched=982 → n_patched=979；"
                   "指标容差 1e-9（sharpe_full 的 ffill 重建会有 ~1e-15 浮点差）；两套基准并列、不混比。"}
    _REF_CACHE[key] = got
    return got


# --------------------------------------------------------------------------- 4d. 目标合约同日配对 / 报价字段可交易性
def target_contract_pairing(trs: list, slip: float = 0.5) -> dict:
    """问：B2 每张票的目标合约，在开仓日当天本地能不能配上报价？分 EOD 层与 15:45–15:55 层。

    EOD 层用原始 ThetaData 文件逐腿查 (date, expiration, right, strike)，只读 lazy scan（按交易日过滤）；
    盘中层本地零个期权分钟文件，所以每条腿都不可能配对到 15:50 的可成交价。
    """
    import polars as pl

    if not trs:
        return {"status": "not_testable", "reason": "没有交易集，无法配对"}
    keys = []
    for x in trs:
        for leg in x.legs:
            keys.append({"sym": x.info["sym"], "date": x.t0, "expiration": leg.exp, "right": leg.right,
                         "strike": float(leg.strike), "leg": "short" if leg.qty < 0 else "long"})
    kdf = pl.DataFrame(keys)
    want_dates = sorted(set(kdf["date"].to_list()))
    cols = ["date", "expiration", "right", "strike", "bid", "ask", "close", "volume", "bid_size", "ask_size"]
    frames, files_used = [], []
    for sym in sorted(set(kdf["sym"].to_list())):
        files = sorted((THETA / sym).glob(f"{sym}_eod_dte50_*.parquet"))
        if not files:                                             # 缺原始文件 fail closed
            return {"status": "not_testable", "reason": f"缺少 {sym} 的 EOD 原始文件，无法配对",
                    "expected_dir": rel(THETA / sym)}
        files_used += [rel(f) for f in files]
        frames.append(pl.concat([scan_eod(f).select(cols) for f in files])
                      .filter(pl.col("date").is_in(want_dates)).collect()
                      .join(kdf.filter(pl.col("sym") == sym), on=["date", "expiration", "right", "strike"], how="inner"))
    g = pl.concat(frames)
    matched = g.height
    agg = g.select([
        (pl.col("ask") > 0).sum().alias("ask_gt0"),
        (pl.col("bid") > 0).sum().alias("bid_gt0"),
        ((pl.col("bid") > 0) & (pl.col("ask") > 0)).sum().alias("two_sided"),
        (pl.col("ask") <= pl.col("bid")).sum().alias("crossed_or_locked"),
        (pl.col("bid_size") == 0).sum().alias("bid_size_0"),
        (pl.col("ask_size") == 0).sum().alias("ask_size_0"),
        (pl.col("volume") == 0).sum().alias("volume_0"),
        (pl.col("close") <= 0).sum().alias("close_le0"),
    ]).row(0, named=True)
    per_leg = (g.group_by("leg").agg(pl.len().alias("n"), ((pl.col("bid") > 0) & (pl.col("ask") > 0)).sum().alias("two_sided"))
               .sort("leg").to_dicts())
    missing = kdf.join(g.select(["date", "expiration", "right", "strike", "sym"]).unique(),
                       on=["sym", "date", "expiration", "right", "strike"], how="anti")
    return {
        "status": "available",
        "n_trades": len(trs), "n_legs_expected": kdf.height,
        "n_unique_contracts": kdf.unique(subset=["sym", "date", "expiration", "right", "strike"]).height,
        "n_trade_dates": len(want_dates), "date_min": want_dates[0].isoformat(), "date_max": want_dates[-1].isoformat(),
        "eod_same_day": {"n_found": matched, "n_missing": missing.height, "missing_examples": missing.head(10).to_dicts(),
                         **{k: int(v) for k, v in agg.items()}, "per_leg": per_leg},
        "intraday_1545_1555": {"n_found": 0, "n_missing": kdf.height,
                               "source": "本地 0 个期权分钟文件（见 minute_quote_availability / minute_proxy_guard）"},
        "verdict": "eod_pairing_available_intraday_pairing_absent",
        "files_used": files_used,
        "note": "EOD 层只说明『同一天、同合约、盘后有 quoted 字段』；bid<=0 的行 bid_size 也是 0（ThetaData 用 0 表示无买盘），"
                f"所以 {int(agg['bid_size_0'])}/{matched} 条腿当天没有可配的买盘，mid 只能由 ask 单边代理。"
                "17:15 ET 的 EOD 报价不是 15:45–15:55 的成交时点。",
    }


# --------------------------------------------------------------------------- 4e. 分钟 bar ≠ 期权 NBBO（防替代）
def classify_timestamped_file(rec: dict) -> str:
    """按 schema（列名/表头）判断一个带时间戳的文件能不能提供期权盘口。

    "期权合约身份"要求 strike 与 (right|expiration) 同时出现；只出现 symbol 的日线/K 线是标的，不是合约。
    """
    if is_raw_eod(rec):
        return 'eod_report_schema'
    cols = [str(c).lower() for c in (rec.get("columns") or [])]
    blob = " ".join(cols) + " " + str(rec.get("header") or "").lower()
    quote = any(k in blob for k in ("bid", "ask"))
    contract = ("strike" in blob) and ("right" in blob or "expiration" in blob)
    bars = any(k in blob for k in ("open", "close", "last", "high", "low"))
    if contract and quote:
        return "option_quote_schema"
    if contract and bars:
        return "option_price_series_schema"
    if bars:
        return "underlying_bars"
    return "timestamp_only_meta"


def intraday_artifact_classes(scan: dict, data_scan: dict) -> dict:
    """把本地所有"名字像分钟/tick"或"带时间戳列"的文件按 schema 与标的分类，明确谁能当期权 NBBO。"""
    hits = []
    for h in (scan.get("hits") or []):
        hits.append({**h, "kind": classify_timestamped_file(h), "origin": "workspace_name_scan"})
    for r in (data_scan.get("timestamp_files") or []):
        hits.append({**r, "kind": classify_timestamped_file(r), "origin": "data_schema_scan"})
    option_ish = [h for h in hits if h["kind"] == "option_quote_schema"]
    underlying = [h for h in hits if h["kind"] == "underlying_bars"]
    underlying = list({h["path"]: h for h in underlying}.values())      # 同一文件可能被两个扫描都命中
    named = [h for h in hits if any(t in h["path"].lower() for t in ("iwm", "spy"))]
    usable = [h for h in option_ish if any(t in h["path"].lower() for t in ("iwm", "spy"))]
    other_opt = [h for h in option_ish if h not in usable]
    by_underlying = {}
    for h in option_ish:
        tok = next((t for t in ("IWM", "SPY", "SPX", "QQQ", "SOXL") if t.lower() in h["path"].lower()), "unknown")
        by_underlying[tok] = by_underlying.get(tok, 0) + 1
    return {
        "workspace_scan_truncated": bool(scan.get("truncated")),
        "n_intraday_candidates": len(hits),
        "n_option_quote_schema": len(option_ish),
        "n_option_quote_schema_iwm_spy": len(usable),
        "n_option_quote_schema_other_underlyings": len(other_opt),
        "n_underlying_bars": len(underlying),
        "option_quote_schema_by_underlying_token": by_underlying,
        "iwm_spy_option_quote_files": [h["path"] for h in usable],
        "other_underlying_option_quote_files": [{"path": h["path"], "bytes": h.get("bytes"),
                                                 "first_data_row": (h.get("header") or [None, None])[-1]}
                                                for h in other_opt],
        "underlying_bar_files": [h["path"] for h in underlying],
        "iwm_spy_named_intraday_files": [h["path"] for h in named],
        "usable_as_option_nbbo": [h["path"] for h in usable],
        "rule": "只有同时带 (timestamp|date+time) 与 strike/right/expiration + bid/ask 的文件才算期权盘口；"
                "标的分钟 K 线只有 OHLCV，没有合约身份，不能冒充期权 NBBO，也不能用来推 15:50 的可成交价；"
                "别的标的（如本地 IB/sample_data/SPX 的 1 分钟/tick 报价）有合约身份但不是 IWM/SPY，同样不能配对 B2 的目标合约。",
        "conclusion": (f"工作区扫描被 --max-scan 截断，不能据此断言本地没有期权分钟盘口；"
                       if scan.get("truncated") else "")
                      + f"本地期权盘口（分钟/tick）文件 {len(option_ish)} 个，其中 IWM/SPY {len(usable)} 个、"
                        f"其他标的 {len(other_opt)} 个（{by_underlying}）；{len(underlying)} 个分钟 K 线是标的 OHLCV，"
                        f"IWM/SPY 命名的共 {len(named)} 个 -> 可当 IWM/SPY 期权 NBBO 的 {len(usable)} 个。",
    }


# --------------------------------------------------------------------------- 4f. available / unsupported / not_testable 边界
def scope_verdicts(*, families: dict, clock: dict, artifacts: dict, pairing: dict,
                   fomc: dict, ref_x: dict, coverage_callput: dict) -> dict:
    """把每个冻结问题标成三档之一，不改口径、不把未知写成通过。"""
    fam = families.get("theta_callput_dte50", {})
    cov = (coverage_callput or {}).get("IWM", {}).get("totals", {})
    rows_ = (coverage_callput or {}).get("IWM", {}).get("totals", {}).get("rows")
    items = [
        {"id": "eod_option_fields", "question": "本地期权 EOD 字段与覆盖", "status": "available",
         "evidence": f"{fam.get('n_files')} 个文件 / {fam.get('total_rows')} 行；IWM 覆盖行数 {rows_}，"
                     f"bid<=0 {cov.get('bid_le0')}，ask<=0 {cov.get('ask_le0')}"},
        {"id": "same_day_eod_pairing", "question": "B2 目标合约在开仓日当天的 EOD 配对",
         "status": "available" if pairing.get("status") == "available" else "not_testable",
         "evidence": f"EOD 找到 {pairing.get('eod_same_day', {}).get('n_found')}/{pairing.get('n_legs_expected')} 条腿，"
                     f"缺 {pairing.get('eod_same_day', {}).get('n_missing')}；两条腿齐全（bid>0 且 ask>0）"
                     f"{pairing.get('eod_same_day', {}).get('two_sided')} 条、bid_size=0（单边无买盘）"
                     f"{pairing.get('eod_same_day', {}).get('bid_size_0')} 条",
         "counts": {"n_legs_expected": pairing.get("n_legs_expected"),
                    "two_sided": pairing.get("eod_same_day", {}).get("two_sided"),
                    "one_sided_no_bid": pairing.get("eod_same_day", {}).get("bid_size_0")}},
        {"id": "minute_nbbo_1545_1555", "question": "IWM/SPY 15:45–15:55 分钟 NBBO 是否存在于本地",
         "status": "not_testable" if artifacts.get("workspace_scan_truncated") else "unsupported",
         "evidence": f"IWM/SPY 期权分钟文件 {artifacts.get('n_option_quote_schema_iwm_spy')} 个；工作区可疑文件名 "
                     f"{artifacts.get('n_intraday_candidates')} 个中可当 IWM/SPY 期权 NBBO 的 "
                     f"{len(artifacts.get('usable_as_option_nbbo') or [])} 个；"
                     f"其他标的的期权分钟/tick 报价 {artifacts.get('n_option_quote_schema_other_underlyings')} 个"
                     f"（{artifacts.get('option_quote_schema_by_underlying_token')}）不能替代",
         "counts": {"n_option_quote_schema": artifacts.get("n_option_quote_schema"),
                    "n_option_quote_schema_iwm_spy": artifacts.get("n_option_quote_schema_iwm_spy"),
                    "n_underlying_bars": artifacts.get("n_underlying_bars")},
         "would_need": "付费档 option_history_quote(interval='1m') 或自建盘中快照采集（要 IWM/SPY，不是 SPX）"},
        {"id": "intraday_same_day_pairing", "question": "目标合约在 15:45–15:55 的同日盘中配对", "status": "unsupported",
         "evidence": f"盘中层找到 {pairing.get('intraday_1545_1555', {}).get('n_found')}/{pairing.get('n_legs_expected')} 条腿"
                     f"（依赖上一条不存在的数据；本地期权分钟报价只有 SPX，配对不上 IWM/SPY 目标合约）",
         "would_need": "逐腿 1 分钟 bid/ask/size 快照 + 采集时刻"},
        {"id": "other_underlying_minute_quotes", "question": "本地其他标的（SPX）的期权分钟/tick 报价",
         "status": "available" if artifacts.get("n_option_quote_schema_other_underlyings") else "unsupported",
         "evidence": f"{artifacts.get('n_option_quote_schema_other_underlyings')} 个文件、"
                     f"{artifacts.get('option_quote_schema_by_underlying_token')}，"
                     f"共 {sum((f.get('bytes') or 0) for f in (artifacts.get('other_underlying_option_quote_files') or []))} 字节；"
                     "有合约身份但不是 IWM/SPY，不能用于本轮目标合约，也不能当 IWM/SPY 的 NBBO 代理",
         "would_need": "同一口径的 IWM/SPY 分钟盘口（当前不存在；SPX 样本不是替代品）"},
        {"id": "tradable_price_at_1550", "question": "15:50 的可成交价/限价成交概率", "status": "unsupported",
         "evidence": "只有 EOD 报价；EOD 字段里没有成交、没有报单、没有 size 时点",
         "would_need": "1 分钟 NBBO + 委托回报"},
        {"id": "report_generation_time", "question": "EOD 报告生成时点（17:15 ET）是否可核对", "status": "unsupported",
         "evidence": clock.get("report_generation_time"), "would_need": "保留 created 为 tz-aware 时间戳列"},
        {"id": "last_quote_time_timezone", "question": "最后报价时点 / 时区是否可查", "status": "unsupported",
         "evidence": f"{clock.get('last_quote_time')}；{clock.get('timezone')}",
         "would_need": "quote_ts（tz-aware, America/New_York）"},
        {"id": "stock_minute_bar_as_option_nbbo", "question": "能否用标的分钟 K 线冒充期权 NBBO", "status": "unsupported",
         "evidence": artifacts.get("conclusion"),
         "would_need": "含合约身份的期权分钟盘口（当前本地没有）"},
        {"id": "signal_clock_vix", "question": "15:45–15:55 的 VIX/VIX3M 信号", "status": "unsupported",
         "evidence": "本地只有 yf 日线收盘（plan.replay 与回测同源，不能证明 15:45 可得）",
         "would_need": "分钟 VIX/VIX3M 或 VIX 期货快照"},
        {"id": "leg_selection_tolerance", "question": "选腿规则与 |Δ| 0.08 容差", "status": "available",
         "evidence": "EOD 口径可逐笔量化（counts.delta_tolerance）；实盘 15:45 活链不可得"},
        {"id": "old_position_valuation", "question": "旧仓占用口径（live vs 回测）", "status": "available",
         "evidence": "两边都是静态 max_loss 占用，代码级对齐（clock_alignment.old_position_valuation）",
         "would_need": "live 的 max_loss 由人工传入，仍缺一次真实运行对账"},
        {"id": "equity_used_for_sizing", "question": "定仓权益时点差异的暴露量", "status": "available",
         "evidence": "counts.equity_timing 给出同日开/平的票数占比，不是收益差",
         "would_need": "15:45–15:55 的账户权益快照才能量化收益差"},
        {"id": "gtc_take_profit_fill", "question": "止盈 GTC 的真实触发日与成交价", "status": "not_testable",
         "evidence": "只能在收盘口径下反解（见 counts.tp_limit 的 n_tp_exits）；触发日与成交价盘中不可见",
         "would_need": "盘中报价 + 委托成交明细"},
        {"id": "expiry_close_cost", "question": "到期『收盘前整组平』的真实成本", "status": "not_testable",
         "evidence": "回测按结算内在价值零成本结算（counts.expiry_close）",
         "would_need": "到期日 15:45–16:00 盘口与成交"},
        {"id": "assignment_settlement", "question": "指派/行权与实物交割", "status": "not_testable",
         "evidence": "回测把它当现金结算，无指派逻辑", "would_need": "券商交割记录或 OCC 结算价重放"},
        {"id": "fomc_2023_06_14_patch", "question": "2023-06-14 FOMC 只读内存修正",
         "status": "available",
         "evidence": f"内存补齐后挡掉 {fomc.get('n_trades_dropped_by_patch')} 笔（2023-06-14 只进内存 FOMC 集合）",
         "counts": {"n_gated_openings_in_uncovered_window": fomc.get("n_gated_openings_in_uncovered_window")}},
        {"id": "six_condition_baseline", "question": "六条件统一基准（$25k/$100k/$1M × slip 0.5/1.0）",
         "status": "available" if ref_x.get("status") == "available" else "not_testable",
         "evidence": f"{ref_x.get('n_conditions')} 个条件全部匹配 = {ref_x.get('all_match')}",
         "counts": {"max_abs_diff": ref_x.get("max_abs_diff")},
         "basis": {"unified_baseline": "补 2023-06-14 后（n=979），数字只与 b2_acceptance/reference_results.json 比",
                   "own_calendar_baseline": "不补 2023-06-14（n=982），数字只与笔记 :9,80 比；两套不可混比",
                   "see": "reference_crosscheck.basis 与 conditions[].own_calendar_baseline"}},
    ]
    by_status = {s: [i["id"] for i in items if i["status"] == s] for s in ("available", "unsupported", "not_testable")}
    return {
        "labels": {
            "available": "本地数据 + 既有引擎能直接量化，报告里给出计数/文件/行号",
            "unsupported": "当前数据档位/时钟不提供该粒度，本地不可能产出（要付费档或自采才能验证）",
            "not_testable": "即使有本地 EOD 也无法判定：需要成交流水/委托回报/指派记录等外部证据",
        },
        "rule": "缺数据一律 fail closed：标 unsupported / not_testable，不写验证通过；17:15 生成时点不等于成交时点。",
        "items": items, "counts_by_status": {k: len(v) for k, v in by_status.items()}, "by_status": by_status,
    }


# --------------------------------------------------------------------------- 实盘路径演练（有界，一天）
def plan_replay_demo(day: date, equity: float = 25_000.0) -> dict:
    import polars as pl
    from data import load
    from strategy import STREAMS, TIERS
    import plan as plan_mod

    rec: dict = {"day": day.isoformat(), "equity": equity}
    try:
        chains = {}
        for sym in sorted({STREAMS[n].sym for n in TIERS["B2"]} | {"SPY"}):
            df = load(sym, 50, start=day, end=day)
            rec[f"{sym}_rows"] = df.height
            chains[sym] = df.drop("date") if not df.is_empty() else df
            del df
        vix = local_yf_daily("^VIX").filter(pl.col("date") == day)["close"]
        v3 = local_yf_daily("^VIX3M").filter(pl.col("date") == day)["close"]
        rec["vix_close"] = float(vix[0]) if vix.len() else None
        rec["vix3m_close"] = float(v3[0]) if v3.len() else None
        out = plan_mod.plan("B2", day, chains, rec["vix_close"] or float("nan"), equity, [], rec["vix3m_close"])
        rec["output"] = out
        rec["source_clock"] = "重放用当日 EOD 收盘盘口 + 当日收盘 VIX/VIX3M；真实 15:45 盘口不可得"
    except Exception as e:                                            # noqa: BLE001
        rec["error"] = f"{type(e).__name__}: {e}"
        rec["traceback_tail"] = traceback.format_exc().splitlines()[-3:]
    return rec


# --------------------------------------------------------------------------- 结论
def code_ref(fname: str, pattern: str) -> dict:
    """代码证据引用：行号由 grep 现场定位；定位不到就写 MARKER_NOT_FOUND，不写死行号。"""
    p = (ROOT / fname) if fname.startswith("IB2/") else (IB2 / "sellput" / "explore" / "opt" / fname)
    got = grep_line(p, pattern)
    return got if got else {"file": rel(p), "line": None, "text": f"MARKER_NOT_FOUND::{pattern}"}


def blockers(scan: dict, fams: dict, clock: dict, data_scan: dict | None = None,
             pairing: dict | None = None) -> list[dict]:
    opt_intra = scan.get("iwm_spy_option_like_intraday_files", [])
    named_intra = scan.get("iwm_spy_named_intraday_files", [])
    dscan = data_scan or {}
    dp = pairing or {}
    eod = dp.get("eod_same_day") or {}
    return [
        {"id": "no_intraday_nbbo",
         "statement": "本地没有 IWM/SPY 期权 15:45–15:55 分钟 NBBO，只有日频 EOD 盘口；目标合约在开仓日无法配对到盘中报价。",
         "evidence": [code_ref("data.py", r"免费档限制"),
                      {"path": "theta_callput_dte50 schema", "detail": "完整 SDK 原始 EOD 字段；研究 date/right 只在读取时转换"},
                      {"path": "本地扫描", "detail": f"{scan['scanned_name_hits']} 个可疑文件名里，"
                       f"IWM/SPY 命名 {len(named_intra)} 个、其中带期权 schema 的 {len(opt_intra)} 个"},
                      {"path": "theta_callput_dte50 文件 schema", "detail": f"共 {fams['theta_callput_dte50']['n_files']} 个 EOD 文件；created/last_trade 不证明 15:50 可成交报价"},
                      {"path": "data/ 全量 schema 扫描", "detail": f"{dscan.get('n_files')} 个 parquet/csv 里带时间戳列 {dscan.get('n_with_timestamp_column')} 个，"
                       f"其中带 strike/right/expiration 的 {len(dscan.get('option_like_with_timestamp', []))} 个"},
                      {"path": "target_contract_pairing", "detail": f"{dp.get('n_trades')} 张票的目标合约：EOD 同日配对 "
                       f"{eod.get('n_found')}/{dp.get('n_legs_expected')} 条腿（其中双边报价 {eod.get('two_sided')} 条），"
                       f"15:45–15:55 层 {dp.get('intraday_1545_1555', {}).get('n_found')} 条"}],
         "impact": "每张票的可成交价、漏成交、盘中触发日都无法验证；不得据此产出盘中净值。",
         "unblock": "付费档 option_history_quote(interval='1m') 或自建盘中快照采集。"},
        {"id": "live_chain_contract_unverified",
         "statement": "plan.py 的实盘输入（含 call 的活链、当时 VIX/VIX3M、持仓 max_loss）没有任何一次真实运行的落盘证据或测试。",
         "evidence": [code_ref("plan.py", r"实盘：把券商实时盘口整理成"),
                      {"path": "IB2/sellput/explore/opt/plan.py", "detail": "全库无 plan 输出/日志；无测试引用"},
                      code_ref("chain.py", r"两边都要有有效双边报价")],
         "impact": "缺 call 的链会让 delta/F 全为 null，plan 只会输出『选不出腿』而不会报错。",
         "unblock": "一次真实运行的下单票 + 快照落盘（字段见 future_data_contract）。"},
    ]


def not_verifiable() -> list[dict]:
    return [
        {"claim": "15:45–15:55 能成交的限价与成交概率", "why": "无分钟 NBBO 与成交记录",
         "would_need": "逐腿 1 分钟 bid/ask/size 快照 + 委托回报"},
        {"claim": "止盈 GTC 的真实触发日与成交价", "why": "回测只在收盘判断，盘中路径不可见",
         "would_need": "盘中报价 + 委托成交明细"},
        {"claim": "到期日『收盘前整组平』的真实成本", "why": "回测按结算价内在价值零成本结算",
         "would_need": "到期日 15:45–16:00 盘口与成交"},
        {"claim": "指派/行权与实物交割处理", "why": "回测把它当现金结算，无指派逻辑",
         "would_need": "券商交割记录或按 OCC 结算价重放"},
        {"claim": "15:45 的 VIX/VIX3M 与收盘值的差异方向", "why": "本地只有日线收盘",
         "would_need": "分钟 VIX/VIX3M 或同日 VIX 期货快照"},
    ]


def data_contract() -> dict:
    return {
        "purpose": "每张实盘票一条记录，供父代理逐单验收（不能用 EOD 反推）",
        "per_leg_required": ["symbol", "expiration", "right", "strike", "bid", "ask", "bid_size", "ask_size",
                             "quote_ts（tz-aware, America/New_York）", "quote_age_seconds"],
        "per_ticket_required": ["tier", "stream", "decision_ts", "signal_inputs{VIX, VIX3M, ts 比, 采集时刻}",
                                "chain_snapshot_id（含 call+put）", "short_delta", "long_strike",
                                "limit_credit_per_share", "max_loss_per_contract", "qty",
                                "order_type/tif", "submit_ts", "fill_ts", "fill_price", "order_status",
                                "equity_used", "open_positions_used[{contract, qty, max_loss_basis, mark_ts}]"],
        "per_exit_required": ["exit_reason（tp/expiry_close/settlement/assign）", "trigger_ts",
                              "fill_ts/fill_price 或 settlement_price+settlement_source", "fees"],
        "account_snapshot_required": ["ts", "equity", "realized_today", "unrealized", "margin_used", "cash"],
        "pipeline_min_change": [
            {"file": "IB2/download/thetadl.py",
             "now": '完整 SDK 原始响应落盘；created/last_trade 保留', "need": "EOD 报告仍不能替代分钟 NBBO"},
            {"file": "IB2/sellput/explore/opt/plan.py", "line": 8,
             "need": "把活链/持仓/权益快照落盘成 JSON，字段同上，供事后逐单对账"},
        ],
        "acceptance_gate": "每张票都能回答：决策时刻、用于决策的 bid/ask 及采集时刻、成交或未成交结果。",
    }


def sanitize(obj):
    """递归把 numpy/polars/日期类型转成 JSON 可序列化值；NaN/±Inf 转 None（不写非法 JSON）。"""
    import numpy as np

    if isinstance(obj, dict):
        return {str(k): sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, np.generic):
        return sanitize(obj.item())
    if isinstance(obj, np.ndarray):
        return [sanitize(v) for v in obj.tolist()]
    if isinstance(obj, float) and (obj != obj or obj in (float("inf"), float("-inf"))):
        return None
    return obj

# --------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="B2 执行/数据口径审计（离线只读）")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--demo-day", default=None, help="实盘路径演练日期，默认取期权缓存最新一天")
    ap.add_argument("--scan-root", default=str(ROOT))
    ap.add_argument("--max-scan", type=int, default=400)
    a = ap.parse_args(argv)
    out_path = Path(a.out)
    t0 = time.time()

    net = block_network()
    env ={"python": sys.version.split()[0], "polars": __import__("polars").__version__,
           "system_tz": time.tzname, "local_now": datetime.now().isoformat(timespec="seconds"),
           "et_now": datetime.now(ET).isoformat(timespec="seconds"),
           "et_date": datetime.now(ET).date().isoformat(),
           "flags": {k: os.environ.get(k) for k in ("PYTHONUTF8", "PYTHONDONTWRITEBYTECODE", "POLARS_MAX_THREADS")}}

    fams = theta_families()
    inv = inventory(fams)
    import signals, final, chain, books, plan, strategy, bt  # noqa: F401  触发模块加载以便统一打补丁
    yf_patch = install_local_yf()
    clock = clock_report()
    scan = intraday_scan(Path(a.scan_root), a.max_scan)
    data_scan = data_dir_timestamp_scan()
    cov = {s: coverage(sorted((THETA / s).glob(f"{s}_eod_dte50_*.parquet"))) for s in ("IWM", "SPY")}
    cov_enr = {s: coverage_enriched(s) for s in ("IWM", "SPY")}
    usage = column_usage()
    alg = alignment()

    built = b2_trades()
    trs = built["trades"]
    repro = portfolio_repro(trs)
    done = repro.pop("done")
    repro.pop("cal")
    cnt = counts(trs, done, sorted({d for x in trs for d in x.dates}))
    flat = [{"stream": x.info["stream"], "sym": x.info["sym"], "t0": x.t0.isoformat(),
             "exp": x.legs[0].exp.isoformat()} for x in trs]
    fomc = fomc_audit(flat)
    artifacts = intraday_artifact_classes(scan, data_scan)
    pairing = target_contract_pairing(trs)
    ref_x = reference_crosscheck()
    if a.demo_day:
        demo = plan_replay_demo(date.fromisoformat(a.demo_day))
    else:
        latest = inv["per_symbol_dates"]["IWM"]["date_max"]
        demo = plan_replay_demo(date.fromisoformat(latest)) if latest else {"error": "no option dates"}

    result = {
        "meta": {**env, "generated_at_local": datetime.now().isoformat(timespec="seconds"),
                 "generated_at_et": datetime.now(ET).isoformat(timespec="seconds"),
                 "audit_dir": rel(HERE), "out_path": str(out_path), "runtime_seconds": round(time.time() - t0, 2),
                 "argv": sys.argv, "offline_patches": net, "yf_daily_patch": yf_patch,
                 "no_write_scope": ["parquet: scan/read only", "pickle: read only", "events.parquet: in-memory only",
                                    "only writable path: --out"],
                 "note_timezone": f"本机时区 {time.tzname}，ET 日期 {datetime.now(ET).date()}；"
                                  f"data.et_today() 也按 ET，避免把本地日期当交易日",
                 "repro": {
                     "workdir": str(ROOT), "python": ".venv/Scripts/python.exe",
                     "run": "PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 "
                            ".venv/Scripts/python.exe IB2/sellput/explore/opt/b2_execution_audit/audit.py",
                     "self_test": "PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 POLARS_MAX_THREADS=2 "
                                  ".venv/Scripts/python.exe -m unittest discover "
                                  "-s IB2/sellput/explore/opt/b2_execution_audit -p test_audit.py -v",
                     "calendar": {"start": "2023-06-01", "end": "2026-09-23",
                                  "fomc_patch_in_memory_only": PATCH_FOMC_DATE.isoformat()},
                     "reference_read_only": rel(REFERENCE),
                     "notes": "IB2/sellput/explore/opt/b2_execution_audit/README.md",
                     "no_download": "block_network() + install_local_yf()；缺缓存 fail closed（missing_caches 非空即视为不可复现）"},
                 },
        "agent_proposed_status": {
            "value": "audit_complete_pending_parent_verification",
            "self_checked": ["离线护栏生效（无联网）", "yf_daily 只读替换清单（unpatched_remaining 为空）",
                              "B2 交易集复现（$25k 现行口径）与笔记参考数字四位小数核对",
                              "六条件统一基准复现父代理 b2_acceptance/reference_results.json（3 资金 × 2 slip）",
                              "FOMC 2023-06-14 只在内存补齐，不写 events.parquet",
                              "目标合约同日配对计数（EOD 层有 / 15:45–15:55 层 0）与报价字段可交易性计数",
                              "分钟文件按 schema 与标的分类：标的 K 线、SPX 分钟报价都不算 IWM/SPY 的 NBBO",
                              "available / unsupported / not_testable 三档边界逐题标注；无分钟数据不写验证通过"],
            "verifier_status": "not_set_by_subagent",
        },
        "inputs_data": {"option_families": fams, "inventory": inv, "coverage_callput_dte50": cov,
                        "coverage_enriched": cov_enr, "column_usage": usage, "events": file_info(OPT.parent / "events.parquet")},
        "clock_inventory": clock,
        "minute_quote_availability": {
            "verdict_iwm_spy": ("scan_truncated_not_conclusive" if scan.get("truncated")
                                else ("not_available_locally" if not scan.get("iwm_spy_option_like_intraday_files")
                                      else "found_review_required")),
            "verdict_ib2_data_root": "not_available_locally" if not data_scan["option_like_with_timestamp"]
                                     else "found_review_required",
            "iwm_spy_option_minute_files": len(scan.get("iwm_spy_option_like_intraday_files", [])),
            "iwm_spy_named_intraday_files": len(scan.get("iwm_spy_named_intraday_files", [])),
            "workspace_option_quote_files_other_underlyings": scan.get("option_like_by_underlying", {}).get("other_underlyings", []),
            "workspace_option_quote_bytes_other_underlyings": scan.get("option_like_other_underlying_bytes"),
            "data_dir_schema_scan": data_scan,
            "scan": {k: v for k, v in scan.items() if k != "hits"},
            "other_symbol_intraday_hits": scan["hits"],
            "conclusion": "IWM/SPY 只能 EOD：15:45–15:55 的真实 NBBO 不存在于本地，无法复现盘中成交，"
                          "不得用 date 或 17:15 生成时间代替 15:50 可成交价。"
                          "工作区里确实存在期权分钟/tick 报价（IB/sample_data/SPX，见 minute_proxy_guard），"
                          "但那是 SPX、不是 IWM/SPY，且与本轮目标合约无法配对，不能替代。"},
        "clock_alignment": alg,
        "b2_trade_set": {"per_stream": built["per_stream"], "missing_caches": built["missing_caches"],
                         "n_trades": len(trs),
                         "reference_numbers": {
                             "basis": "own_calendar_no_fomc_patch（原日历，不补 2023-06-14；与统一基准不可混比）",
                             "cagr": 2.3617, "cagr_pct": "236.17%", "maxdd": -0.1681,
                             "sharpe_trading_days_ffill": 3.973, "worst_m": -0.0985,
                             "source": B2_NOTE,
                             "not_comparable_with": "reference_crosscheck 的统一基准（补 2023-06-14，n=979）"},
                         "reference_crosscheck": {
                             "cagr_4dp": round(repro.get("cagr") or 0, 4), "maxdd_4dp": round(repro.get("maxdd") or 0, 4),
                             "sharpe_3dp": round(repro.get("sharpe_trading_days_ffill") or 0, 3),
                             "worst_m_4dp": round(repro.get("worst_m") or 0, 4),
                             "match": round(repro.get("cagr") or 0, 4) == 2.3617
                                      and round(repro.get("maxdd") or 0, 4) == -0.1681
                                      and round(repro.get("sharpe_trading_days_ffill") or 0, 3) == 3.973
                                      and round(repro.get("worst_m") or 0, 4) == -0.0985,
                             "note": "复现口径 = f18_report：out/trades 缓存 + ENTRY + fomc_ok + portfolio($25k 整数张)；"
                                     "参考值来自笔记《b2-capital-granularity-and-tail-budget》第 9 行与第 80 行"}},
        "counts": cnt,
        "fomc_readonly_check": fomc,
        "plan_replay_demo": demo,
        "minute_proxy_guard": artifacts,
        "target_contract_pairing": pairing,
        "reference_crosscheck": ref_x,
        "scope_verdicts": scope_verdicts(families=fams, clock=clock, artifacts=artifacts, pairing=pairing,
                                         fomc=fomc, ref_x=ref_x, coverage_callput=cov),
        "blockers": blockers(scan, fams, clock, data_scan, pairing),
        "not_verifiable": not_verifiable(),
        "future_data_contract": data_contract(),
    }
    result = sanitize(result)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"out": str(out_path), "runtime_s": result["meta"]["runtime_seconds"],
                      "n_trades": len(trs), "cagr": repro.get("cagr"), "maxdd": repro.get("maxdd"),
                      "minute_verdict_iwm_spy": result["minute_quote_availability"]["verdict_iwm_spy"],
                      "pairing": {"n_legs": pairing.get("n_legs_expected"),
                                  "eod_found": (pairing.get("eod_same_day") or {}).get("n_found"),
                                  "intraday_found": (pairing.get("intraday_1545_1555") or {}).get("n_found")},
                      "scope": result["scope_verdicts"]["counts_by_status"],
                      "six_condition_match": ref_x.get("all_match"),
                      "fomc_dropped": fomc["n_trades_dropped_by_patch"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
