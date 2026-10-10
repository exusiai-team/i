"""回测产出的统一格式：逐日净值、成交明细、事件（拒单、缺报价、退回 EOD）与元信息；Parquet + JSON 存取。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import polars as pl

EQUITY_SCHEMA = {"date": pl.Date, "equity": pl.Float64, "cash": pl.Float64, "inplay": pl.Float64, "n_pos": pl.Int64}
EVENT_SCHEMA = {"at": pl.Datetime, "kind": pl.String, "tag": pl.String, "detail": pl.String}
TRADE_SCHEMA = {"id": pl.Int64, "tag": pl.String, "opened": pl.Datetime, "closed": pl.Datetime, "qty": pl.Int64,
                "open_net": pl.Float64, "close_net": pl.Float64, "risk": pl.Float64, "pnl": pl.Float64, "exit": pl.String,
                "fallback": pl.Boolean, "expiration": pl.Date, "legs": pl.String}


@dataclass
class Result:
    equity: pl.DataFrame
    trades: pl.DataFrame
    events: pl.DataFrame
    meta: dict

    @property
    def capital(self) -> float:
        return self.meta["capital"]

    def until(self, end) -> "Result":
        """截到 end（含）：同起点、同本金的较短窗口的结果。回测只看过去、窗口末不强平，所以与直接跑那段逐位相同
        （test_backtest 有核对）；成交明细按了结时刻截，期末仍持有的仓位不出现。"""
        eq = self.equity.filter(pl.col("date") <= end)
        cut = pl.datetime(end.year, end.month, end.day) + pl.duration(days=1)
        meta = {**self.meta, "window": [self.meta["window"][0], str(end)]}
        return Result(eq, self.trades.filter(pl.col("closed") < cut), self.events.filter(pl.col("at") < cut), meta)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        self.equity.write_parquet(path / "equity.parquet")
        self.trades.write_parquet(path / "trades.parquet")
        self.events.write_parquet(path / "events.parquet")
        (path / "meta.json").write_text(json.dumps(self.meta, ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Result":
        path = Path(path)
        return cls(pl.read_parquet(path / "equity.parquet"), pl.read_parquet(path / "trades.parquet"),
                   pl.read_parquet(path / "events.parquet"), json.loads((path / "meta.json").read_text(encoding="utf-8")))
