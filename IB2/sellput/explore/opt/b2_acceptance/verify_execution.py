"""Independent checks of the local evidence used by the execution audit."""
from __future__ import annotations
import json
from pathlib import Path
import pyarrow.parquet as pq
from verify_core import HERE, ROOT, OPT, load

def main():
    audit = load(OPT / 'b2_execution_audit/audit.json')
    checked = []
    for symbol in ('IWM', 'SPY'):
        files = sorted((ROOT / 'IB2/data/theta' / symbol).glob(f'{symbol}_eod_dte50_*.parquet'))
        assert files, symbol
        for p in files:
            metadata = pq.ParquetFile(p)
            schema = metadata.schema_arrow
            names = set(schema.names)
            assert {'date', 'expiration', 'strike', 'right', 'bid', 'ask'} <= names, p
            times = [f.name for f in schema if str(f.type).startswith(('timestamp', 'time32', 'time64'))]
            assert not times, (p, times)
            checked.append(dict(path=p.relative_to(ROOT).as_posix(), rows=metadata.metadata.num_rows, intraday_fields=times))
    minute = audit['minute_quote_availability']
    assert minute['verdict_iwm_spy'] == 'not_available_locally'
    assert minute['verdict_ib2_data_root'] == 'not_available_locally'
    assert minute['iwm_spy_option_minute_files'] == 0
    assert not minute['data_dir_schema_scan']['option_like_with_timestamp']
    assert not minute['data_dir_schema_scan']['iwm_spy_with_timestamp']
    assert not minute['scan']['truncated'], 'A truncated inventory is not complete absence evidence'
    assert audit['fomc_readonly_check']['n_trades_dropped_by_patch'] == 3
    result = dict(owner='parent_verifier', verifier_status='execution_evidence_verified_not_execution_prices',
                  checked_source_files=checked, source_files=len(checked),
                  reported_inventory_files=minute['data_dir_schema_scan']['n_files'],
                  minute_quote_verdict=minute['verdict_iwm_spy'],
                  limitations=['No IWM/SPY intraday NBBO in audited local sources',
                               'Daily date and EOD report generation time do not prove a 15:45-15:55 fill',
                               'No executable intraday equity curve or new OOS is certified'])
    (HERE / 'execution_verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS', len(checked), 'IWM/SPY raw option files; no intraday timestamp')

if __name__ == '__main__':
    main()
