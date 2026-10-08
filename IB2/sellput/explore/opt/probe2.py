import time
from datetime import date
from thetadata import ThetaClient
c = ThetaClient(dotenv_path="../.env")
def t(name, f):
    try:
        r = f(); print(f"OK  {name}: {r.shape} first={r['created'].min()} last={r['created'].max()}")
    except Exception as e:
        print(f"ERR {name}: {type(e).__name__} {str(e)[:160]}")
    time.sleep(3.3)
t("SPY put 2023-05-25..06-08", lambda: c.option_history_eod(start_date=date(2023,5,25), end_date=date(2023,6,8), symbol="SPY", expiration="*", right="put", max_dte=5))
t("SPXW put 2023-06", lambda: c.option_history_eod(start_date=date(2023,6,1), end_date=date(2023,6,5), symbol="SPXW", expiration="*", right="put", max_dte=5))
t("VIX idx 2010", lambda: c.index_history_eod(symbol="VIX", start_date=date(2010,1,4), end_date=date(2010,1,20)))
t("VIX idx 2020", lambda: c.index_history_eod(symbol="VIX", start_date=date(2020,3,2), end_date=date(2020,3,20)))
t("VIX idx 2023-06", lambda: c.index_history_eod(symbol="VIX", start_date=date(2023,6,1), end_date=date(2023,6,20)))
t("SPX idx 2023-06", lambda: c.index_history_eod(symbol="SPX", start_date=date(2023,6,1), end_date=date(2023,6,20)))
t("VIX9D idx", lambda: c.index_history_eod(symbol="VIX9D", start_date=date(2023,6,1), end_date=date(2023,6,20)))
t("VIX3M idx", lambda: c.index_history_eod(symbol="VIX3M", start_date=date(2023,6,1), end_date=date(2023,6,20)))
t("stock SPY 2023-06", lambda: c.stock_history_eod("SPY", date(2023,6,1), date(2023,6,20)))
t("stock SPY 2024-09", lambda: c.stock_history_eod("SPY", date(2024,9,20), date(2024,10,5)))
t("SPY put last", lambda: c.option_history_eod(start_date=date(2026,9,21), end_date=date(2026,9,25), symbol="SPY", expiration="*", right="put", max_dte=3))
