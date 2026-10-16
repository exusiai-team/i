"""ThetaData 参考资料（D6）→ data/extra/theta/raw/ref/：利率 EOD、交易日历、期权到期日清单。
python download/thetaref.py [--rates] [--calendar] [--expirations SPY SPXW ...] [--cache data/extra/theta/raw]

- 全部是小请求（每个代号 / 年份 / root 一次），每次运行整份重下、原子覆盖，不做续传。
- 帐号的利率订阅是 FREE：2024-01-01 以前的利率被服务端拒绝（2026-10-16 探针），所以利率从 2024-01-01 起。
- 落盘保留 SDK 返回的全部列、类型、值与行序（同 thetadl），zstd 19。
- 与 thetadl 共用请求槽与登录：同一账户新登录会踢掉别的会话，所以只在没有其它下载进程时运行（IB2/AGENTS.md 八.5）。

输出：
  ref/rate/<SYM>_rate_eod.parquet          interest_rate_history_eod，RATES 里 12 个代号
  ref/calendar/calendar_<YYYY>.parquet     calendar_year：休市与半日市
  ref/expirations/<ROOT>_expirations.parquet  option_list_expirations：该 root 的全部到期日
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from paths import THETA_EXTRA
import thetadl as T

RATES = ['SOFR', 'TREASURY_M1', 'TREASURY_M3', 'TREASURY_M6', 'TREASURY_Y1', 'TREASURY_Y2', 'TREASURY_Y3',
         'TREASURY_Y5', 'TREASURY_Y7', 'TREASURY_Y10', 'TREASURY_Y20', 'TREASURY_Y30']
RATE_FIRST = date(2024, 1, 1)
CAL_YEARS = range(2020, 2027)


def _get(call):
    """一次请求：占一个请求槽，瞬时错误按 thetadl 的分类重试；无数据返回 None。"""
    for attempt in range(5):
        try:
            with T.request_slot(T.DEFAULT_RPM, T.SLOTS):
                return call()
        except Exception as e:  # noqa: BLE001
            kind = T._kind(e)
            if kind == 'nodata':
                return None
            if kind in ('transient', 'session', 'dropped') and attempt < 4:
                T.time.sleep(5 * 2 ** attempt)
                continue
            raise


def _write(df, path: Path, log):
    if df is None or df.is_empty():
        log(f'  {path.name}：无数据')
        return
    T._atomic_parquet(df, path)
    log(f'  {path.name}：{df.height} 行')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rates', action='store_true')
    ap.add_argument('--calendar', action='store_true')
    ap.add_argument('--expirations', nargs='*', default=None, help='要列到期日的 root')
    ap.add_argument('--tier', default=T.TIER, choices=list(T.TIERS))
    ap.add_argument('--cache', type=Path, default=THETA_EXTRA)
    a = ap.parse_args(argv)
    log = lambda s: print(s, flush=True)
    out = a.cache / 'ref'
    with T.SingleSession():
        c = T.make_client(a.tier)
        if a.rates:
            end = T.last_complete_day()
            for sym in RATES:
                _write(_get(lambda: c.interest_rate_history_eod(sym, RATE_FIRST, end)),
                       out / 'rate' / f'{sym}_rate_eod.parquet', log)
        if a.calendar:
            for year in CAL_YEARS:
                _write(_get(lambda: c.calendar_year(str(year))), out / 'calendar' / f'calendar_{year}.parquet', log)
        for root in a.expirations or []:
            _write(_get(lambda: c.option_list_expirations(symbol=root)),
                   out / 'expirations' / f'{root}_expirations.parquet', log)
    return 0


if __name__ == '__main__':
    sys.exit(main())
