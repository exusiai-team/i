"""Parent-owned checks of frozen B2 delivery artifacts; no strategy search."""
from __future__ import annotations
import csv
import itertools
import json
import math
from datetime import date
from pathlib import Path
import polars as pl

HERE = Path(__file__).resolve().parent
OPT = HERE.parent
ROOT = HERE.parents[4]
CAPITALS = (25000, 100000, 1000000)
SLIPS = (0.5, 1.0)
MODES = ('legacy', 'current_equity')
CHECKS = []

def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))

def check(name, ok, **evidence):
    CHECKS.append(dict(name=name, passed=bool(ok), **evidence))
    if not ok:
        raise AssertionError(f'{name}: {evidence}')

def matrix(label, data, cases):
    keys = [(r['case'], int(r['capital']), float(r['slip']), r['sizing_mode']) for r in data['results']]
    expected = set(itertools.product(cases, CAPITALS, SLIPS, MODES))
    check(label + '_matrix', len(keys) == len(set(keys)) and set(keys) == expected, rows=len(keys))
    for r in data['results']:
        check(label + '_finite_metrics', all(math.isfinite(r[k]) for k in ('cagr', 'dd', 'sharpe_full', 'worst_m', 'IS', 'REP')),
              case=r['case'], capital=r['capital'], slip=r['slip'], sizing_mode=r['sizing_mode'])

def curves(label, path, in_dollars, cases, ref):
    df = pl.read_csv(path, try_parse_dates=True)
    if in_dollars:
        df = df.with_columns((pl.col('equity') / pl.col('capital')).alias('equity'))
    for case, cap, slip, mode in itertools.product(cases, CAPITALS, SLIPS, MODES):
        d = df.filter((pl.col('case') == case) & (pl.col('capital') == cap) & (pl.col('slip') == slip) & (pl.col('sizing_mode') == mode)).sort('date')
        refd = ref.filter((pl.col('capital') == cap) & (pl.col('slip') == slip)).sort('date')
        ok = d.height == 688 and d['date'].n_unique() == 688 and d['date'].to_list() == refd['date'].to_list()
        check(label + '_calendar', ok, case=case, capital=cap, slip=slip, mode=mode, rows=d.height)
        check(label + '_equity_finite', all(math.isfinite(v) and v > 0 for v in d['equity']), case=case, capital=cap, slip=slip, mode=mode)
        if case == 'baseline' and mode == 'legacy':
            err = float((d['equity'] - refd['equity']).abs().max())
            check(label + '_original_engine_daily', err < 1e-10, capital=cap, slip=slip, max_normalized_error=err)
    return df

def gate_logs(path):
    n = nh = no = 0
    by = {}
    with path.open(encoding='utf-8', newline='') as f:
        for r in csv.DictReader(f):
            n += 1
            holdings, orders = json.loads(r['spy_holdings']), json.loads(r['orders'])
            hit = any(h['total'] < 0 for h in holdings)
            assert bool(int(r['trigger_total'])) == hit, r
            assert bool(int(r['trigger_market'])) == any(h['market'] < 0 for h in holdings), r
            halve = r['case'] == 'unconditional_half' or (r['case'] == 'gate_half' and hit)
            assert bool(int(r['halve'])) == halve, r
            for h in holdings:
                nh += 1
                assert h['stream'] in ('spy_fri5', 'spy_thu6') and h['t0'] < r['date'] < h['exp'], (r['date'], h)
                assert h['units'] > 0 and float(h['units']).is_integer() and h['k'] >= 1, h
                assert math.isclose(h['market'] - h['entry_cost'], h['total'], rel_tol=1e-10, abs_tol=1e-8), h
            for o in orders:
                no += 1
                assert o['stream'] == 'iwm_mon2' and bool(o['halved']) == halve, o
                assert float(o['filled_units']).is_integer() and 0 <= o['filled_units'] <= o['target_units'], o
                expected = math.floor(o['target_units_full'] / 2) if halve else o['target_units_full']
                assert o['target_units'] == expected, o
            key = (r['case'], int(float(r['capital'])), float(r['slip']), r['sizing_mode'])
            v = by.setdefault(key, dict(total_days=0, market_days=0, cost_only_days=[], target_difference_dates=[], halved_fills=0))
            v['total_days'] += int(hit)
            v['market_days'] += int(r['trigger_market'])
            if hit and not int(r['trigger_market']):
                v['cost_only_days'].append(r['date'])
                if orders:
                    v['target_difference_dates'].append(r['date'])
            v['halved_fills'] += sum(bool(o['halved']) and bool(o['filled']) for o in orders)
    check('gate_independent_ledger_checks', n > 0, decision_rows=n, holdings_checked=nh, orders_checked=no)
    return [dict(case=k[0], capital=k[1], slip=k[2], sizing_mode=k[3], **v) for k, v in by.items()]

def comparisons(data):
    base = {(r['capital'], r['slip'], r['sizing_mode']): r for r in data['results'] if r['case'] == 'baseline'}
    out = []
    for r in data['results']:
        if r['case'] == 'baseline':
            continue
        b = base[r['capital'], r['slip'], r['sizing_mode']]
        out.append(dict(case=r['case'], capital=r['capital'], slip=r['slip'], sizing_mode=r['sizing_mode'],
                        cagr=r['cagr'], dd=r['dd'], cagr_difference=r['cagr']-b['cagr'], dd_difference=r['dd']-b['dd'],
                        return_and_drawdown_better=r['cagr']>b['cagr'] and r['dd']>b['dd']))
    return out

def main():
    result = dict(owner='parent_verifier', verifier_status='running', checks=CHECKS)
    try:
        ref = pl.read_parquet(HERE / 'reference_daily.parquet')
        g = load(OPT / 'b2_gate_research/out/results.json')
        l = load(OPT / 'b2_ladder_research/results.json')
        matrix('gate', g, ('baseline', 'gate_half', 'unconditional_half'))
        matrix('ladder', l, ('baseline', 'ladder_match', 'ladder_guard'))
        gc = curves('gate', OPT / 'b2_gate_research/out/equity.csv', True, ('baseline', 'gate_half', 'unconditional_half'), ref)
        lc = curves('ladder', OPT / 'b2_ladder_research/daily_equity.csv', False, ('baseline', 'ladder_match', 'ladder_guard'), ref)
        for cap, slip in itertools.product(CAPITALS, SLIPS):
            pred = (pl.col('case') == 'baseline') & (pl.col('capital') == cap) & (pl.col('slip') == slip) & (pl.col('sizing_mode') == 'current_equity')
            a, b = gc.filter(pred).sort('date'), lc.filter(pred).sort('date')
            err = float((a['equity'] - b['equity']).abs().max())
            check('current_equity_cross_engine', err < 1e-10, capital=cap, slip=slip, max_normalized_error=err)
        result['gate_definition_audit'] = gate_logs(OPT / 'b2_gate_research/out/decisions.csv')
        result['gate_comparisons'] = comparisons(g)
        result['ladder_comparisons'] = comparisons(l)
        result['verifier_status'] = 'core_checks_passed_pending_full_acceptance'
    except Exception as exc:
        result['verifier_status'] = 'failed'
        result['error'] = str(exc)
        raise
    finally:
        (HERE / 'core_verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(result['verifier_status'], 'checks=', len(CHECKS), 'failures=', sum(not x['passed'] for x in CHECKS))

if __name__ == '__main__':
    main()
