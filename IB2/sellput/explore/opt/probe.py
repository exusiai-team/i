"""探测 ThetaData 免费档能取什么：历史深度、call、指数、VIX。"""
import time, traceback
from datetime import date
from thetadata import ThetaClient
c = ThetaClient(dotenv_path="../.env")
def t(name, f):
    t0 = time.time()
    try:
        r = f()
        print(f"OK  {name}: {getattr(r,'shape',None)} {time.time()-t0:.1f}s")
        try: print(r.head(3))
        except Exception: pass
    except Exception as e:
        print(f"ERR {name}: {type(e).__name__} {str(e)[:250]}")
    time.sleep(3.3)
t("SPY call eod 2026-08", lambda: c.option_history_eod(start_date=date(2026,8,3), end_date=date(2026,8,4), symbol="SPY", expiration="*", right="call", max_dte=10))
t("SPY put eod 2022-03", lambda: c.option_history_eod(start_date=date(2022,3,1), end_date=date(2022,3,2), symbol="SPY", expiration="*", right="put", max_dte=10))
t("SPY put eod 2023-01", lambda: c.option_history_eod(start_date=date(2023,1,3), end_date=date(2023,1,4), symbol="SPY", expiration="*", right="put", max_dte=10))
t("SPY put eod 2023-05", lambda: c.option_history_eod(start_date=date(2023,5,1), end_date=date(2023,5,2), symbol="SPY", expiration="*", right="put", max_dte=10))
t("SPXW eod", lambda: c.option_history_eod(start_date=date(2026,8,3), end_date=date(2026,8,4), symbol="SPXW", expiration="*", right="put", max_dte=3))
t("SPX eod", lambda: c.option_history_eod(start_date=date(2026,8,3), end_date=date(2026,8,4), symbol="SPX", expiration="*", right="put", max_dte=3))
t("VIX opt eod", lambda: c.option_history_eod(start_date=date(2026,8,3), end_date=date(2026,8,4), symbol="VIX", expiration="*", right="call", max_dte=40))
t("VIX index eod", lambda: c.index_history_eod(symbol="VIX", start_date=date(2026,8,3), end_date=date(2026,8,10)))
t("SPX index eod", lambda: c.index_history_eod(symbol="SPX", start_date=date(2026,8,3), end_date=date(2026,8,10)))
t("stock eod 2018", lambda: c.stock_history_eod("SPY", date(2018,1,2), date(2018,1,10)))
t("greeks eod", lambda: c.option_history_greeks_eod(start_date=date(2026,8,3), end_date=date(2026,8,3), symbol="SPY", expiration="*", right="put", max_dte=10))
t("OI", lambda: c.option_history_open_interest(start_date=date(2026,8,3), end_date=date(2026,8,3), symbol="SPY", expiration="*", right="put", max_dte=10))
t("quote 1m", lambda: c.option_history_quote(start_date=date(2026,8,3), end_date=date(2026,8,3), symbol="SPY", expiration="*", right="put", max_dte=3, interval="1m"))
