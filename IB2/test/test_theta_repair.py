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


class _Api:
    """假 HfApi：bucket 上还没有 STATE（下载抛错 → 从 TARGETS 起步）；记下写回的清单。"""
    def __init__(self, rels):
        self.rels, self.saved = rels, None

    def download_bucket_files(self, *a, **k):
        raise FileNotFoundError

    def get_bucket_paths_info(self, bucket, paths):
        from types import SimpleNamespace
        return [SimpleNamespace(path=p, size=100) for p in paths]

    def batch_bucket_files(self, bucket, add):
        import json
        if add[0][1] == repair.STATE:                       # 中断标记（CRASH_STATE）另记
            self.saved = json.loads(Path(add[0][0]).read_text(encoding='utf-8'))
        else:
            self.marks = [*getattr(self, 'marks', []), json.loads(Path(add[0][0]).read_text(encoding='utf-8'))]


def test_sweep_probes_then_repairs_only_hits(tmp_path, monkeypatch):
    """插空扫：远端文件尾已有目标日的直接移出（不探测）；服务端无数据的不修；有数据的把探测响应交给 repair_one（pre）；
    "原文件已有"不算新补；清单变了写回 bucket。"""
    import json
    syms = ('QQQ', 'SPY', 'IWM', 'GLD')
    targets = [{'rel': f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet',
                'days': ['2022-10-21']} for s in syms]
    f = tmp_path / 't.json'
    f.write_text(json.dumps(targets), encoding='utf-8')
    monkeypatch.setattr(repair, 'TARGETS', f)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair, 'remote_days',                 # GLD 远端已补好
                        lambda rel, size: {date(2022, 10, 21)} if 'GLD' in rel else {date(2022, 10, 20)})
    day = pl.DataFrame({'date': [20221021]})
    probed = []

    def fake(client, sym, a, b, p):
        probed.append(sym)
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
    api = _Api(targets)
    res = repair.sweep_days(api, object(), log=lambda _: None)
    assert 'GLD' not in probed                                  # 远端已补好：不探测
    assert set(called) == {'SPY', 'IWM'}                        # QQQ 无数据：不修
    assert all(list(p) == [date(2022, 10, 21)] for p in called.values())
    assert all(isinstance(v, Path) for p in called.values() for v in p.values())   # 探测响应落盘传路径，不留在内存里
    assert [r['rel'].split('/')[1] for r in res['out']] == ['underlying=SPY']
    assert res['done'] == 1 and res['left'] == 1
    assert [t['rel'].split('/')[1] for t in api.saved] == ['underlying=QQQ']   # 写回 bucket 的只剩 QQQ
    assert res['nodata'] == 1 and res['probe_err'] == [] and res['tail_err'] == []


def _sweep_case(tmp_path, monkeypatch, syms, fake, tail=None, budget_s=300):
    import json
    targets = [{'rel': f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet',
                'days': ['2022-10-21']} for s in syms]
    f = tmp_path / 't.json'
    f.write_text(json.dumps(targets), encoding='utf-8')
    monkeypatch.setattr(repair, 'TARGETS', f)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair, 'remote_days', tail or (lambda rel, size: {date(2022, 10, 20)}))
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', fake)
    monkeypatch.setattr(repair, 'repair_one', lambda api, client, t, log, pre=None: {'rel': t['rel'], 'status': '已补并上传'})
    logs = []
    res = repair.sweep_days(_Api(targets), object(), log=logs.append, budget_s=budget_s)
    return res, logs


def test_sweep_separates_server_nodata_from_request_errors(tmp_path, monkeypatch):
    """探测时服务端回「无数据」与请求出错（断流、超时、权限）分开计数：出错的逐个记日志、留在清单里，不算"仍无数据"。"""
    def fake(client, sym, a, b, p):
        if sym == 'QQQ':
            raise RuntimeError('NoDataFoundError: No data found')
        if sym == 'SPY':
            raise RuntimeError('gRPC status Unavailable: Stream removed')
        return pl.DataFrame({'date': [20221021]})
    res, logs = _sweep_case(tmp_path, monkeypatch, ('QQQ', 'SPY', 'IWM'), fake)
    assert res['nodata'] == 1 and res['left'] == 2
    assert len(res['probe_err']) == 1 and 'SPY' in res['probe_err'][0] and 'Stream removed' in res['probe_err'][0]
    assert any('探测出错' in s and 'SPY' in s for s in logs)
    assert any('无数据 1' in s and '探测出错 1' in s for s in logs)         # 汇总行分开报


def test_sweep_reports_unread_tails_and_budget_skips(tmp_path, monkeypatch):
    """文件尾读不出要报出来（照常去探测）；时间预算用完没探测的目标单独计数，不混进"无数据"。"""
    def tail(rel, size):
        if 'SPY' in rel:
            raise OSError('Range 请求 503')
        return {date(2022, 10, 20)}

    def fake(client, sym, a, b, p):
        raise RuntimeError('No data found')
    res, logs = _sweep_case(tmp_path, monkeypatch, ('QQQ', 'SPY'), fake, tail=tail)
    assert len(res['tail_err']) == 1 and 'SPY' in res['tail_err'][0] and '503' in res['tail_err'][0]
    assert res['nodata'] == 2                                              # 文件尾读不出的照常探测
    res, logs = _sweep_case(tmp_path, monkeypatch, ('QQQ', 'SPY'), fake, budget_s=-1)
    assert res['skipped'] == 2 and res['nodata'] == 0 and res['left'] == 2


def test_sweep_keeps_other_days_of_same_file(tmp_path, monkeypatch):
    """同一月文件一天一条：补上其中一天，只移出那一条，同文件别的缺日留在清单（2026-12-10 修：原来按文件移出）。"""
    import json
    rel = 'option_quoteb_1s/underlying=QQQ/year=2022/month=08/QQQ_quoteb_1s_0930-1615_b5_n3_dte10_202208.parquet'
    targets = [{'rel': rel, 'days': [d]} for d in ('2022-08-01', '2022-08-03')]
    f = tmp_path / 't.json'
    f.write_text(json.dumps(targets), encoding='utf-8')
    monkeypatch.setattr(repair, 'TARGETS', f)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair, 'remote_days', lambda rel, size: {date(2022, 8, 2)})

    def fake(client, sym, a, b, p):
        if a == date(2022, 8, 3):
            raise RuntimeError('No data found')
        return pl.DataFrame({'date': [20220801]})
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote-band', fake)
    monkeypatch.setattr(repair, 'repair_one', lambda api, client, t, log, pre=None: {'rel': t['rel'], 'status': '已补并上传'})
    api = _Api(targets)
    res = repair.sweep_days(api, object(), log=lambda _: None)
    assert res['left'] == 1
    assert api.saved == [{'rel': rel, 'days': ['2022-08-03']}]


def test_sweep_puts_previously_crashed_target_last_and_skips_after_max(tmp_path, monkeypatch):
    """上一轮修到一半整轮中断（bucket 上 inflight 还在）：记一次中断，这轮排到最后；满 MAX_CRASH 次跳过、留在清单里；
    每次修之前写 inflight，正常走完清掉，补好的不再记中断。"""
    import json
    syms = ('QQQ', 'SPY', 'IWM')
    targets = [{'rel': f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet',
                'days': ['2022-10-21']} for s in syms]
    key = lambda s: f"{targets[syms.index(s)]['rel']} 2022-10-21"   # noqa: E731
    f = tmp_path / 't.json'
    f.write_text(json.dumps(targets), encoding='utf-8')
    monkeypatch.setattr(repair, 'TARGETS', f)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair, 'remote_days', lambda rel, size: {date(2022, 10, 20)})
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', lambda client, sym, a, b, p: pl.DataFrame({'date': [20221021]}))
    order = []
    monkeypatch.setattr(repair, 'repair_one', lambda api, client, t, log, pre=None:
                        order.append(t['rel'].split('/')[1]) or {'rel': t['rel'], 'status': '已补并上传'})

    class Api(_Api):
        def __init__(self, crash):
            super().__init__(targets)
            self.crash = crash

        def download_bucket_files(self, bucket, pairs, raise_on_missing_files=True):
            if pairs[0][0] != repair.CRASH_STATE:
                raise FileNotFoundError
            Path(pairs[0][1]).write_text(json.dumps(self.crash), encoding='utf-8')
    api = Api({'inflight': key('QQQ'), 'crashes': {key('IWM'): repair.MAX_CRASH}})
    res = repair.sweep_days(api, object(), log=lambda _: None)
    assert order == ['underlying=SPY', 'underlying=QQQ']        # QQQ 上轮中断：排最后；IWM 已满次数：跳过
    assert len(res['crashed']) == 1 and 'IWM' in res['crashed'][0]
    assert [t['rel'].split('/')[1] for t in api.saved] == ['underlying=IWM']
    assert [m['inflight'] for m in api.marks] == [key('SPY'), key('QQQ'), None]
    assert api.marks[0]['crashes'] == {key('QQQ'): 1, key('IWM'): repair.MAX_CRASH}
    assert api.marks[-1]['crashes'] == {key('IWM'): repair.MAX_CRASH}   # 补好的 QQQ 不再记中断


def _rotation_case(tmp_path, monkeypatch, crash, fake, share=0.5):
    import json
    syms = ('QQQ', 'SPY', 'IWM', 'GLD')
    targets = [{'rel': f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet',
                'days': ['2022-10-21']} for s in syms]
    f = tmp_path / 't.json'
    f.write_text(json.dumps(targets), encoding='utf-8')
    monkeypatch.setattr(repair, 'TARGETS', f)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair, 'PROBE_SHARE', share)
    monkeypatch.setattr(repair, 'PROBE_WORKERS', 1)                # 单线程：探测顺序确定
    monkeypatch.setattr(repair, 'remote_days', lambda rel, size: {date(2022, 10, 20)})
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', fake)
    fixed = []
    monkeypatch.setattr(repair, 'repair_one', lambda api, client, t, log, pre=None:
                        fixed.append(t['rel'].split('/')[1][11:]) or {'rel': t['rel'], 'status': '仍缺，不上传'})

    class Api(_Api):
        def download_bucket_files(self, bucket, pairs, raise_on_missing_files=True):
            if pairs[0][0] != repair.CRASH_STATE:
                raise FileNotFoundError
            Path(pairs[0][1]).write_text(json.dumps(crash), encoding='utf-8')
    api = Api(targets)
    key = lambda s: f"{targets[syms.index(s)]['rel']} 2022-10-21"   # noqa: E731
    return api, fixed, key


def test_probe_order_and_hot_cold_carry_over(tmp_path, monkeypatch):
    """上一轮有数据没修的先探、上一轮无数据的最后探；本轮结果写回 hot / cold，下一轮照此排序。"""
    import threading
    order, lock = [], threading.Lock()

    def fake(client, sym, a, b, p):
        with lock:
            order.append(sym)
        if sym in ('QQQ', 'GLD'):
            raise RuntimeError('No data found')
        return pl.DataFrame({'date': [20221021]})
    rel = lambda s: f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet 2022-10-21'  # noqa: E731
    api, fixed, key = _rotation_case(tmp_path, monkeypatch, {'hot': [rel('IWM')], 'cold': [rel('QQQ')]}, fake)
    res = repair.sweep_days(api, object(), log=lambda _: None)
    assert order[0] == 'IWM' and order[-1] == 'QQQ'
    assert fixed[0] == 'IWM'
    last = api.marks[-1]
    assert set(last['hot']) == {key('IWM'), key('SPY')} and set(last['cold']) == {key('QQQ'), key('GLD')}
    assert last['inflight'] is None and res['left'] == 4


def test_probe_budget_keeps_previous_rotation(tmp_path, monkeypatch):
    """探测预算用完没探到的：上一轮的 hot / cold 原样留着，不被清掉。"""
    def fake(client, sym, a, b, p):
        raise AssertionError('预算为 0，不该探测')
    rel = lambda s: f'option_quote_1m/underlying={s}/year=2022/month=10/{s}_quote_1m_0930-1615_dte45_202210.parquet 2022-10-21'  # noqa: E731
    api, fixed, key = _rotation_case(tmp_path, monkeypatch, {'hot': [rel('IWM')], 'cold': [rel('QQQ')]}, fake, share=0)
    res = repair.sweep_days(api, object(), log=lambda _: None)
    assert res['skipped'] == 4 and not fixed
    assert api.marks[-1]['hot'] == [key('IWM')] and api.marks[-1]['cold'] == [key('QQQ')]


def _splice_api(tmp_path, src):
    import shutil
    from types import SimpleNamespace
    up = {}

    class Api:
        def get_bucket_paths_info(self, b, ps):
            return [SimpleNamespace(path=p, size=Path(up.get(p, src)).stat().st_size) for p in ps]

        def download_bucket_files(self, b, pairs, raise_on_missing_files=True):
            for _, q in pairs:
                Path(q).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, q)

        def batch_bucket_files(self, b, add):
            for a, p in add:
                keep = tmp_path / 'up' / p.replace('/', '__')
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(a, keep)
                up[p] = keep
    return Api(), up


def test_month_with_probed_day_is_spliced_streaming(tmp_path, monkeypatch):
    """盘中月文件、缺的天已在 pre（探测响应落盘的路径）：不拆分片、不 run_job，按日期插回原位，与完整月逐值逐行序相同。"""
    days = [date(2024, 6, d) for d in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 17, 18, 20, 21, 24, 25, 26, 27, 28)]
    full = _month(days)
    rel = 'option_quote_1m/underlying=IWM/year=2024/month=06/IWM_quote_1m_0930-1615_dte45_202406.parquet'
    src = tmp_path / 'src.parquet'
    full.filter(pl.col('date') != 20240621).write_parquet(src, row_group_size=4)
    hit = tmp_path / 'hit.parquet'
    full.filter(pl.col('date') == 20240621).write_parquet(hit)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair.R, 'ROOT', tmp_path / 'noroot')
    monkeypatch.setattr(T.Downloader, 'run_job', lambda *a, **k: (_ for _ in ()).throw(AssertionError('不该重建')))
    api, up = _splice_api(tmp_path, src)
    t = {'rel': rel, 'days': ['2024-06-21']}
    res = repair.repair_one(api, None, t, print, pre={date(2024, 6, 21): hit})
    assert res['status'] == '已补并上传' and res['added'] == 3
    assert pl.read_parquet(up[f'{repair.R.REMOTE}/{rel}']).equals(full)
    assert not (tmp_path / 'work' / 'new' / rel).exists()        # 上传后本地新文件删掉，不占盘
    res = repair.repair_one(api, None, {'rel': rel, 'days': ['2024-06-20']}, print,
                            pre={date(2024, 6, 20): full.filter(pl.col('date') == 20240620)})
    assert res['status'].startswith('目标日原文件已有')
    wrong = full.filter(pl.col('date') == 20240620)            # 响应日期与目标日不符：不上传
    res = repair.repair_one(api, None, {'rel': rel, 'days': ['2024-06-19']}, print, pre={date(2024, 6, 19): wrong})
    assert res['status'].startswith('响应里的日期')


def test_month_splice_refuses_unsorted_month(tmp_path, monkeypatch):
    days = [date(2024, 6, 3), date(2024, 6, 5), date(2024, 6, 4)]
    rel = 'option_quote_1m/underlying=IWM/year=2024/month=06/IWM_quote_1m_0930-1615_dte45_202406.parquet'
    src = tmp_path / 'src.parquet'
    _month(days).write_parquet(src)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair.R, 'ROOT', tmp_path / 'noroot')
    api, up = _splice_api(tmp_path, src)
    day = _month([date(2024, 6, 6)])
    res = repair.repair_one(api, None, {'rel': rel, 'days': ['2024-06-06']}, print, pre={date(2024, 6, 6): day})
    assert res['status'].startswith('原月文件日期不是升序') and not up


def test_month_splice_refuses_schema_change(tmp_path, monkeypatch):
    days = [date(2024, 6, 3), date(2024, 6, 5)]
    rel = 'option_quote_1m/underlying=IWM/year=2024/month=06/IWM_quote_1m_0930-1615_dte45_202406.parquet'
    src = tmp_path / 'src.parquet'
    _month(days).write_parquet(src)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair.R, 'ROOT', tmp_path / 'noroot')
    api, up = _splice_api(tmp_path, src)
    day = _month([date(2024, 6, 4)]).with_columns(pl.col('bid').cast(pl.Float32))
    res = repair.repair_one(api, None, {'rel': rel, 'days': ['2024-06-04']}, print, pre={date(2024, 6, 4): day})
    assert res['status'].startswith('列名或类型') and not up


def test_splice_year_file_inserts_day_in_place(tmp_path, monkeypatch):
    """EOD / OI 年文件：缺的那天按 date 稳定排序插回原位，原有行逐行不变；已有的天跳过；列类型不一致不上传。"""
    import shutil
    from types import SimpleNamespace
    rel = 'option_eod/underlying=ZZZ/year=2020/ZZZ_eod_dte120_202001-202012.parquet'
    old = pl.DataFrame({'date': [20200102, 20200102, 20200106], 'strike': [1, 2, 3], 'expiration': [20200117] * 3})
    src = tmp_path / 'src.parquet'
    old.write_parquet(src)
    up = {}

    class Api:
        def get_bucket_paths_info(self, b, ps):
            return [SimpleNamespace(path=p, size=up[p].stat().st_size if p in up else src.stat().st_size) for p in ps]

        def download_bucket_files(self, b, pairs, raise_on_missing_files=True):
            for _, q in pairs:
                Path(q).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, q)

        def batch_bucket_files(self, b, add):
            for a, p in add:
                up[p] = Path(a)
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    monkeypatch.setattr(repair.R, 'ROOT', tmp_path / 'noroot')
    day = pl.DataFrame({'date': [20200103, 20200103], 'strike': [9, 8], 'expiration': [20200117] * 2})
    res = repair.repair_one(Api(), None, {'rel': rel, 'days': ['2020-01-03']}, print, pre={date(2020, 1, 3): day})
    assert res['status'] == '已补并上传'
    new = pl.read_parquet(res['out'])
    assert new['date'].to_list() == [20200102, 20200102, 20200103, 20200103, 20200106]
    assert new['strike'].to_list() == [1, 2, 9, 8, 3]
    res = repair.repair_one(Api(), None, {'rel': rel, 'days': ['2020-01-02']}, print, pre={})
    assert res['status'].startswith('目标日原文件已有')
    bad = day.with_columns(pl.col('strike').cast(pl.Float64))
    res = repair.repair_one(Api(), None, {'rel': rel, 'days': ['2020-01-03']}, print, pre={date(2020, 1, 3): bad})
    assert res['status'].startswith('列名或类型')


# ------------------------------------------------------------------ 部分缺失：逐合约补（gapfix_file / gap_sweep）

def _rows(day, exp, k, right, n=2):
    return [dict(date=day, ms_of_day=34_200_000 + i * 1000, expiration=exp, strike=k, right=right, bid=1.0, ask=1.1)
            for i in range(n)]


class _GapApi:
    """假 HfApi：bucket 是 {远端路径: 本地文件}；download 复制、batch 记下上传 / 删除。"""
    def __init__(self, tmp, files):
        import shutil
        self.tmp, self.store, self.shutil = tmp, dict(files), shutil
        self.deleted = []

    def get_bucket_paths_info(self, b, ps):
        from types import SimpleNamespace
        return [SimpleNamespace(path=p, size=Path(self.store[p]).stat().st_size) for p in ps if p in self.store]

    def download_bucket_files(self, b, pairs, raise_on_missing_files=True):
        for r, q in pairs:
            if r not in self.store:
                raise FileNotFoundError(r)
            Path(q).parent.mkdir(parents=True, exist_ok=True)
            self.shutil.copy(self.store[r], q)

    def batch_bucket_files(self, b, add=None, delete=None):
        for a, p in add or []:
            keep = self.tmp / 'up' / p.replace('/', '__')
            keep.parent.mkdir(parents=True, exist_ok=True)
            self.shutil.copy(a, keep)
            self.store[p] = keep
        for p in delete or []:
            self.store.pop(p)
            self.deleted.append(p)


def _gap_setup(tmp_path, monkeypatch, rel, old, gaps):
    import json
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')
    tmp_path.mkdir(parents=True, exist_ok=True)
    src = tmp_path / 'src.parquet'
    old.write_parquet(src)
    files = {f'{repair.R.REMOTE}/{rel}': src}
    if gaps is not None:
        g = tmp_path / 'src.gaps.json'
        g.write_text(json.dumps({'gaps': gaps}), encoding='utf-8')
        files[f'{repair.R.REMOTE}/{rel[:-len(".parquet")]}.gaps.json'] = g
    return _GapApi(tmp_path, files)


def test_insert_contract_band_and_isolate_order():
    """现价带一天内按（到期日，行权价）串接；_isolate 拆出来的按（到期日，put 先 call 后，行权价）。插进去原有行顺序不动。"""
    day = pl.DataFrame(_rows(1, 10, 1.0, 'C') + _rows(1, 10, 3.0, 'P') + _rows(1, 20, 1.0, 'P'))
    add = pl.DataFrame(_rows(1, 10, 2.0, 'C', n=1))
    got = repair.insert_contract(day, add, band=True)
    assert got.select('expiration', 'strike').rows()[:5] == [(10, 1.0), (10, 1.0), (10, 2.0), (10, 3.0), (10, 3.0)]
    iso = pl.DataFrame(_rows(1, 10, 1.0, 'P') + _rows(1, 10, 3.0, 'P') + _rows(1, 10, 1.0, 'C') + _rows(1, 20, 1.0, 'P'))
    got = repair.insert_contract(iso, pl.DataFrame(_rows(1, 10, 2.0, 'P', n=1)), band=False)
    assert got['strike'].to_list()[:5] == [1.0, 1.0, 2.0, 3.0, 3.0]
    got = repair.insert_contract(iso, pl.DataFrame(_rows(1, 10, 9.0, 'C', n=1)), band=False)
    assert got.select('expiration', 'right', 'strike').row(6) == (10, 'C', 9.0)      # call 段末尾、下一个到期日之前
    got = repair.insert_contract(iso, pl.DataFrame(_rows(1, 30, 1.0, 'C', n=1)), band=False)
    assert got.row(-1, named=True)['expiration'] == 30                              # 排在最后


def test_gapfix_band_file_inserts_contract_and_shrinks_gaps(tmp_path, monkeypatch):
    """1 秒现价带：拿到的合约插回那天原位，别的天原样，.gaps.json 只去掉补上的；仍损坏的留着、带原因；不改动的文件不上传。"""
    import json
    rel = 'option_quoteb_1s/underlying=QQQ/year=2022/month=08/QQQ_quoteb_1s_0930-1615_b5_n3_dte10_202208.parquet'
    full = pl.DataFrame(_rows(20220801, 20220805, 1.0, 'C') + _rows(20220801, 20220805, 2.0, 'C')
                        + _rows(20220801, 20220805, 3.0, 'C') + _rows(20220802, 20220805, 1.0, 'C'))
    old = full.filter(~((pl.col('date') == 20220801) & (pl.col('strike') == 2.0)))
    gaps = [{'sym': 'QQQ', 'date': '2022-08-01', 'expiration': '2022-08-05', 'right': 'both', 'strike': 2.0, 'error': 'Corrupt'},
            {'sym': 'QQQ', 'date': '2022-08-02', 'expiration': '2022-08-05', 'right': 'both', 'strike': 9.0, 'error': 'Corrupt'}]
    api = _gap_setup(tmp_path, monkeypatch, rel, old, gaps)

    class Client:
        def option_history_quote(self, symbol, expiration, strike, right, date, interval, start_time, end_time):
            assert right == 'both' and interval == '1s'
            if strike == '9.000':
                raise RuntimeError('Corrupt FIT data')
            return full.filter((pl.col('date') == 20220801) & (pl.col('strike') == 2.0))
    ent = [{'rel': rel, **{k: g[k] for k in ('date', 'expiration', 'right', 'strike')}} for g in gaps]
    res = repair.gapfix_file(api, Client(), rel, ent, print, deadline=1e18)
    assert res['status'].startswith('补上 1 个') and len(res['fixed']) == 1
    assert len(res['still']) == 1 and 'corrupt' in res['still'][0]['why']
    new = pl.read_parquet(api.store[f'{repair.R.REMOTE}/{rel}'])
    assert new.equals(full)                                          # 插回原位：与从未缺过的文件逐行相同
    left = json.loads(Path(api.store[f'{repair.R.REMOTE}/{rel[:-8]}.gaps.json']).read_text(encoding='utf-8'))['gaps']
    assert [g['strike'] for g in left] == [9.0]
    # 全都拿不到：不下文件、不上传
    api2 = _gap_setup(tmp_path / 'b', monkeypatch, rel, old, gaps)
    before = dict(api2.store)
    res = repair.gapfix_file(api2, Client(), rel, ent[1:], print, deadline=1e18)
    assert res['fixed'] == [] and api2.store == before and not (tmp_path / 'b' / 'up').exists()


def test_gapfix_isolate_file_uses_single_contract_fetch_and_drops_empty_gaps(tmp_path, monkeypatch):
    """1 分钟报价（_isolate 拆出来的）：按单边、行权价调 ENDPOINTS[ep].fetch；补完 .gaps.json 空了就删远端那个文件；
    返回的列类型与原文件不同就不上传。"""
    from types import SimpleNamespace
    rel = 'option_quote_1m/underlying=IWM/year=2024/month=06/IWM_quote_1m_0930-1615_dte45_202406.parquet'
    full = pl.DataFrame(_rows(20240603, 20240607, 1.0, 'P') + _rows(20240603, 20240607, 2.0, 'P')
                        + _rows(20240603, 20240607, 1.0, 'C') + _rows(20240604, 20240607, 1.0, 'P'))
    hole = (pl.col('date') == 20240603) & (pl.col('strike') == 2.0)
    old = full.filter(~hole)
    gaps = [{'sym': 'IWM', 'date': '2024-06-03', 'expiration': '2024-06-07', 'right': 'put', 'strike': 2.0, 'error': 'x'}]
    asked = []

    def fetch(client, sym, d, p, e, right=None, strike=None):
        asked.append((d, e, right, strike))
        return full.filter(hole)
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', SimpleNamespace(fetch=fetch))
    api = _gap_setup(tmp_path, monkeypatch, rel, old, gaps)
    ent = [{'rel': rel, 'date': '2024-06-03', 'expiration': '2024-06-07', 'right': 'put', 'strike': 2.0}]
    res = repair.gapfix_file(api, object(), rel, ent, print, deadline=1e18)
    assert asked == [(date(2024, 6, 3), date(2024, 6, 7), 'put', 2.0)]
    assert res['status'].startswith('补上 1 个')
    assert pl.read_parquet(api.store[f'{repair.R.REMOTE}/{rel}']).equals(full)
    assert api.deleted == [f'{repair.R.REMOTE}/{rel[:-8]}.gaps.json']
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', SimpleNamespace(
        fetch=lambda *a, **k: full.filter(hole).with_columns(pl.col('strike').cast(pl.Float32))))
    api = _gap_setup(tmp_path / 'b', monkeypatch, rel, old, gaps)
    res = repair.gapfix_file(api, object(), rel, ent, print, deadline=1e18)
    assert res['fixed'] == [] and res['status'].startswith('返回的列名或类型')


def test_gapfix_skips_contract_already_in_file(tmp_path, monkeypatch):
    """清单过期（整月重下时已拿到）：文件当天已有这个合约，不重复插，不改文件，算补好；1 分钟单边看 right。"""
    from types import SimpleNamespace
    rel = 'option_quote_1m/underlying=IWM/year=2024/month=06/IWM_quote_1m_0930-1615_dte45_202406.parquet'
    old = pl.DataFrame(_rows(20240603, 20240607, 2.0, 'P') + _rows(20240603, 20240607, 3.0, 'C'))
    call = pl.DataFrame(_rows(20240603, 20240607, 2.0, 'C'))
    monkeypatch.setitem(T.ENDPOINTS, 'option-quote', SimpleNamespace(
        fetch=lambda c, s, d, p, e, right=None, strike=None: old.filter(pl.col('strike') == 2.0) if right == 'put' else call))
    api = _gap_setup(tmp_path, monkeypatch, rel, old, None)
    put = {'rel': rel, 'date': '2024-06-03', 'expiration': '2024-06-07', 'right': 'put', 'strike': 2.0}
    res = repair.gapfix_file(api, object(), rel, [put], print, deadline=1e18)
    assert res['status'].startswith('1 个已在文件里') and len(res['fixed']) == 1 and not (tmp_path / 'up').exists()
    res = repair.gapfix_file(api, object(), rel, [{**put, 'right': 'call'}], print, deadline=1e18)   # 同行权价另一边：要插
    assert res['status'].startswith('补上 1 个')
    assert pl.read_parquet(api.store[f'{repair.R.REMOTE}/{rel}'])['right'].to_list() == ['P', 'P', 'C', 'C', 'C', 'C']


def test_gapfix_band_check_derives_missing_contracts(tmp_path, monkeypatch):
    """行数异常少的天（check='band'）：按 _band_contracts 算应有合约，只请求文件里没有的那些。"""
    rel = 'option_quoteb_1s/underlying=QQQ/year=2022/month=08/QQQ_quoteb_1s_0930-1615_b5_n3_dte10_202208.parquet'
    full = pl.DataFrame(_rows(20220801, 20220805, 1.0, 'C') + _rows(20220801, 20220805, 2.0, 'C'))
    old = full.filter(pl.col('strike') == 1.0)
    api = _gap_setup(tmp_path, monkeypatch, rel, old, None)
    monkeypatch.setattr(T, '_band_contracts', lambda c, s, d, p: [(date(2022, 8, 5), 1.0), (date(2022, 8, 5), 2.0)])
    asked = []

    class Client:
        def option_history_quote(self, symbol, expiration, strike, right, date, interval, start_time, end_time):
            asked.append(strike)
            return full.filter(pl.col('strike') == float(strike))
    res = repair.gapfix_file(api, Client(), rel, [{'rel': rel, 'date': '2022-08-01', 'check': 'band'}], print, deadline=1e18)
    assert asked == ['2.000'] and res['checked'] and res['status'].startswith('补上 1 个')
    assert pl.read_parquet(api.store[f'{repair.R.REMOTE}/{rel}']).equals(full)


def test_gap_sweep_updates_state(tmp_path, monkeypatch):
    """清单：补上的移出；没补上的 tries+1、记原因；band 核对条目换成算出的具体合约；出错的文件条目原样留着（tries+1）。"""
    import json
    st = tmp_path / 'state.json'
    a, b, c = (f'option_quoteb_1s/underlying={s}/year=2022/month=08/{s}_quoteb_1s_0930-1615_b5_n3_dte10_202208.parquet'
               for s in ('AAA', 'BBB', 'CCC'))
    state = [{'rel': a, 'date': '2022-08-01', 'expiration': '2022-08-05', 'right': 'both', 'strike': 1.0},
             {'rel': a, 'date': '2022-08-01', 'expiration': '2022-08-05', 'right': 'both', 'strike': 2.0, 'tries': 3},
             {'rel': b, 'date': '2022-08-02', 'check': 'band'},
             {'rel': c, 'date': '2022-08-03', 'expiration': '2022-08-05', 'right': 'both', 'strike': 1.0}]
    st.write_text(json.dumps(state), encoding='utf-8')
    api = _GapApi(tmp_path, {repair.GAPS_STATE: st})
    monkeypatch.setattr(repair, 'WORK', tmp_path / 'work')

    def fake(api, client, rel, entries, log, deadline):
        if rel == a:
            return dict(rel=rel, fixed=[repair.gap_key(entries[0])], still=[{**entries[1], 'why': 'corrupt x'}],
                        checked=True, status='ok')
        if rel == b:
            g = {'rel': b, 'date': '2022-08-02', 'expiration': '2022-08-05', 'right': 'both', 'strike': 7.0, 'why': '无数据'}
            return dict(rel=rel, fixed=[], still=[g], checked=True, status='ok')
        raise OSError('boom')
    monkeypatch.setattr(repair, 'gapfix_file', fake)
    res = repair.gap_sweep(api, object(), log=lambda _: None)
    saved = json.loads(Path(api.store[repair.GAPS_STATE]).read_text(encoding='utf-8'))
    key = {(g['rel'][-40:-35], g.get('strike'), g.get('check')): g for g in saved}
    assert res['fixed'] == 1 and res['left'] == 3 and len(res['err']) == 1
    assert {k[:2] for k in key} == {(a[-40:-35], 2.0), (b[-40:-35], 7.0), (c[-40:-35], 1.0)}
    assert key[(a[-40:-35], 2.0, None)]['tries'] == 4 and key[(a[-40:-35], 2.0, None)]['why'] == 'corrupt x'
    assert key[(b[-40:-35], 7.0, None)]['tries'] == 1
    assert key[(c[-40:-35], 1.0, None)]['tries'] == 1


def test_sweep_runs_days_then_gaps_and_sums_left(tmp_path, monkeypatch):
    """入口 sweep：先整天（预算六成），再部分缺失（剩余预算）；left 两张清单合计，部分缺失清单读不出按 1 计。"""
    calls = []
    monkeypatch.setattr(repair, 'sweep_days', lambda api, client, log, budget_s: calls.append(('d', budget_s)) or
                        {'left': 0, 'out': [], 'done': 0, 'nodata': 0, 'skipped': 0,
                                                           'probe_err': [], 'tail_err': [], 'fix_err': []})
    monkeypatch.setattr(repair, 'gap_sweep', lambda api, client, log, budget_s: calls.append(('g', budget_s)) or
                        {'left': None})
    res = repair.sweep(object(), object(), log=lambda _: None, budget_s=100)
    assert calls[0] == ('d', 60) and calls[1][0] == 'g' and 99 < calls[1][1] <= 100     # 整天那段没用完的也归部分缺失
    assert res['left'] == 1 and res['days_left'] == 0


def _verify_mod(monkeypatch):
    monkeypatch.setitem(sys.modules, 'repair', repair)
    spec = importlib.util.spec_from_file_location('theta_verify_gaps', HERE / 'verify_gaps.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _NoData(Exception):
    pass


class _VerifyClient:
    """假 ThetaData：2016-04-29 交易日、04-30 周末；MARA 股票 09-20 有 EOD；到期日清单只有 0429（不含 0920）。"""
    def __init__(self):
        outer = self

        class MD:
            def stock_history_eod(self, sym, a, b):
                return {'close': [1.0]} if (sym, a) in {('MARA', '20160920'), ('AMD', '20160429')} else {'close': []}

            def index_history_eod(self, sym, a, b):
                raise _NoData('No data found')

            def option_list_dates(self, rt, sym, exp, strike=None, right=None):
                outer.asked.append((rt, sym, exp, strike, right))
                if rt == 'open_interest':
                    raise ValueError('bad request type')
                return {'date': ['20160428', '20160429'] if sym == 'AMD' else ['20160919']}
        self.asked = []
        self._md = MD()

    def _df(self, r):
        return pl.DataFrame(r)

    def calendar_year(self, y):
        return pl.DataFrame({'date': ['2016-11-24'], 'type': ['full_close']})   # 实测只列特殊日子

    def option_list_expirations(self, sym):
        return pl.DataFrame({'symbol': [sym, sym], 'expiration': ['20160429', '20160923']})


def test_verify_classifies_remaining_gaps(monkeypatch):
    v = _verify_mod(monkeypatch)
    monkeypatch.setattr(T, '_kind', lambda e: 'nodata' if isinstance(e, _NoData) else 'other')
    c = _VerifyClient()
    ask = v.Asker(c)
    far = 1e18
    amd = {'rel': 'option_quoteb_1s/underlying=AMD/year=2016/month=04/AMD_quoteb_1s_0930-1615_b3_n2_dte10_201604.parquet',
           'days': ['2016-04-29']}
    mara = {'rel': 'option_oi/underlying=MARA/year=2016/MARA_oi_dte120_201601-201612.parquet', 'days': ['2016-09-20']}
    weekend = {**amd, 'days': ['2016-04-30']}
    assert v.whole_day(ask, amd, far)['verdict'] == '服务端清单里有这天，但请求拿不到'
    r = v.whole_day(ask, mara, far)
    assert r['verdict'] == '服务端日期清单里没有这天' and r['listed'].startswith('eod')   # open_interest 不认就退到 eod
    assert v.whole_day(ask, weekend, far)['verdict'] == '不是交易日'
    assert v.whole_day(ask, amd, 0)['verdict'] == '没问到（到时）'
    assert v.whole_day(ask, {**amd, 'days': ['2016-11-24']}, far)['verdict'] == '不是交易日'
    g = {'rel': amd['rel'], 'date': '2016-04-29', 'expiration': '2016-04-29', 'right': 'C', 'strike': 7.5}
    assert v.partial(ask, g, far)['verdict'] == '服务端清单里有这天，但请求拿不到'
    assert ('quote', 'AMD', '20160429', '7.500', 'call') in c.asked


def test_verify_once_runs_only_without_marker(monkeypatch, tmp_path):
    v = _verify_mod(monkeypatch)
    monkeypatch.setattr(repair, 'WORK', tmp_path)
    ran, uploaded = [], []
    monkeypatch.setattr(v, 'run', lambda api, client, log, d: ran.append(1) or {'days': {}, 'parts': {}, 'md': '## x'})

    class Api:
        def __init__(self, have):
            self.have = have

        def get_bucket_paths_info(self, bucket, paths):
            return [object()] if self.have else []

        def batch_bucket_files(self, bucket, add):
            uploaded.extend(dst for _, dst in add)
    assert v.once(Api(True), None) is None and not ran
    assert v.once(Api(False), None)['md'] == '## x' and uploaded == [v.ONCE_MARK]
