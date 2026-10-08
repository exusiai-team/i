"""Parent-owned independent reference for the delegated B2 research.
No strategy changes; existing portfolio engine, cache-only inputs.
"""
from __future__ import annotations
import json
import pickle
import socket
import sys
from dataclasses import replace
from datetime import date
from functools import lru_cache
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(OPT))

def deny_network(*args, **kwargs):
    raise RuntimeError('Acceptance is offline; missing caches are not regenerated')

import data

@lru_cache(None)
def local_daily(ticker, start='1990-01-01'):
    return pl.read_parquet(data.YF / (ticker.replace('^', '_') + '.parquet'))

data.yf_daily = local_daily
socket.socket.connect = deny_network
socket.socket.connect_ex = deny_network

import final
import strategy
from bt import portfolio, stats
from g_lib import report

def load_trades(slip):
    trades = []
    for name, rf in strategy.TIERS['B2'].items():
        stream = strategy.STREAMS[name]
        sp = strategy.backtest_spec(stream)
        cfg = sp['cfg']
        path = final.OUT / 'trades' / f"{cfg['sym']}_{final._key({**cfg, 'slip': slip})}.pkl"
        cached = pickle.loads(path.read_bytes())
        gate = final.ENTRY[sp['entry']]
        for x in cached:
            sig = final._sig().get(x.t0)
            if sig is not None and gate(sig) and strategy.fomc_ok(stream, x.t0, x.legs[0].exp):
                trades.append(replace(x, info={'w': rf / .1, 'stream': name}))
    return trades

def run_reference():
    original = strategy.fomc_days()
    all_rows, curves = [], []
    full_cal = local_daily('SPY').select('date')
    for slip in (.5, 1.):
        strategy._FOMC = original
        old = load_trades(slip)
        cal = sorted({d for x in old for d in x.dates})
        assert cal[0] == date(2023, 6, 1) and cal[-1] == date(2026, 9, 23)
        strategy._FOMC = original | {date(2023, 6, 14)}
        trades = load_trades(slip)
        for capital in (25_000, 100_000, 1_000_000):
            eq, done = portfolio(trades, cal, .1, max_util=1., cash_rate=None, integer_notional=capital)
            eq = eq.with_columns(pl.col('equity') / capital)
            filled = full_cal.filter(pl.col('date').is_between(cal[0], cal[-1])).join(eq, on='date', how='left').with_columns(pl.col('equity').forward_fill())
            r = dict(case='baseline', capital=capital, slip=slip, sizing_mode='legacy',
                     start=str(cal[0]), end=str(cal[-1]), **report(eq),
                     sharpe_full=stats(filled)['sharpe'], trades=len(done))
            all_rows.append(r)
            curves.append(eq.with_columns(pl.lit(capital).alias('capital'), pl.lit(slip).alias('slip'), pl.lit('legacy').alias('sizing_mode')))
            print(f"REFERENCE ${capital} slip={slip} CAGR={r['cagr']:.4%} DD={r['dd']:.4%} Sh={r['sharpe_full']:.6f}")
    strategy._FOMC = original
    result = dict(owner='parent_verifier', calendar_patch=['2023-06-14'], results=all_rows)
    (HERE / 'reference_results.json').write_text(json.dumps(result, indent=2, default=str), encoding='utf-8')
    pl.concat(curves, how='diagonal_relaxed').write_parquet(HERE / 'reference_daily.parquet')
    return result

if __name__ == '__main__':
    run_reference()
