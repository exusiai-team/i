"""repair.py 离线单测：月文件拆回日分片、Downloader 只补缺的那天、拼回后与原月文件逐值相同（假 SDK，不联网）。
uv run python -B -m pytest IB2/test/test_theta_repair.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parents[1] / 'sellput' / 'explore' / 'theta_standard'
_spec = importlib.util.spec_from_file_location('theta_repair', HERE / 'repair.py')
repair = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = repair
_spec.loader.exec_module(repair)
T = repair.T


def _month(days):
    rows = []
    for d in days:
        v = d.year * 10000 + d.month * 100 + d.day
        for k in range(3):
            rows.append(dict(date=v, ms_of_day=34_200_000 + k * 60_000, expiration=v + 7, strike=100.0 + k, right='C',
                             bid=1.0 + k, ask=1.1 + k))
    return pl.DataFrame(rows)


def test_split_then_fill_one_day_rebuilds_month(tmp_path, monkeypatch):
    days = [date(2024, 6, d) for d in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 17, 18, 20, 21, 24, 25, 26, 27, 28)]
    full = _month(days)
    name = 'IWM_quote_1m_0930-1615_dte45_202406'
    ep, params, (a, b) = T._parse_name('IWM', name)
    job = T.job_at(ep, 'IWM', a, b, dict(params), tmp_path / 'extra')
    assert job.out.name == name + '.parquet'
    gone = date(2024, 6, 21)
    orig = tmp_path / 'orig.parquet'
    full.filter(pl.col('date') != 20240621).write_parquet(orig)
    have = repair.split_parts(orig, job)
    assert gone not in have and len(have) == len(days) - 1

    asked = []

    def fake(client, sym, x, y, p):
        asked.append(x)
        v = x.year * 10000 + x.month * 100 + x.day
        if x.weekday() >= 5 or x == date(2024, 6, 19):          # 周末不发请求；6-19 休市：回无数据
            raise RuntimeError('No data found')
        return full.filter(pl.col('date') == v)
    monkeypatch.setitem(T.ENDPOINTS, ep, fake)
    T.Downloader(object(), log=lambda _: None).run_job(job)
    assert gone in asked and not set(asked) & set(have)        # 只请求没分片的日子
    got = pl.read_parquet(job.out)
    assert got.equals(full)                                     # 拼回后与完整月逐值、逐行序相同
    assert repair.same_days(orig, job.out, have)


def test_sweep_probes_then_repairs_only_hits(tmp_path, monkeypatch):
    """插空扫：服务端无数据的目标不修；有数据的把探测响应交给 repair_one（pre），"原文件已有"不算新补。"""
    import json
    targets = [{'rel': f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet',
                'days': ['2022-10-21']} for s in ('QQQ', 'SPY', 'IWM')]
    f = tmp_path / 't.json'
    f.write_text(json.dumps(targets), encoding='utf-8')
    monkeypatch.setattr(repair, 'TARGETS', f)
    day = pl.DataFrame({'date': [20221021]})

    def fake(client, sym, a, b, p):
        if sym == 'QQQ':
            raise RuntimeError('No data found')
        return day
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', fake)
    called = {}

    def fake_repair(api, client, t, log, pre=None):
        sym = t['rel'].split('/')[1].split('=')[1]
        called[sym] = pre
        return {'rel': t['rel'], 'status': '已补并上传' if sym == 'SPY' else '目标日原文件已有，跳过'}
    monkeypatch.setattr(repair, 'repair_one', fake_repair)
    out = repair.sweep(None, object(), log=lambda _: None)
    assert set(called) == {'SPY', 'IWM'}                        # QQQ 无数据：不修
    assert all(list(p) == [date(2022, 10, 21)] for p in called.values())
    assert [r['rel'].split('/')[1] for r in out] == ['underlying=SPY']
