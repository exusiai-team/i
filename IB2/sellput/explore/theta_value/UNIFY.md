# Value 缺失資料補下與統一（D1–D6）

依據：Elaina 2026-10-16 的文件「ThetaData Value 下載與精簡規格」。下載一律用 `download/thetadl.py` 與本目錄的
`manifest.py` / `run.py`（Python SDK + numba 解碼），不用 Theta Terminal HTTP。進度與決定記在 PR 描述。

## 探針（2026-10-16，Value 帳號，伺服器實際回覆）

| 請求 | 結果 |
|---|---|
| SPY 期權 EOD 2024-03，max_dte 50 / 120 | 73,200 行 41.3s / 102,694 行 38.2s：耗時不隨 dte 增加 |
| SPY 持倉量 2024-03 多日、dte120 | 可，103,606 行 44.0s |
| at-time `expiration=*` 多日 | 拒：「start and end must be the same」 |
| at-time SPY 單日 dte60（15:59） | 8,866 行 24.7s |
| quote SPY 單日 15:30–16:00 dte60，1m / 5m | 131,068 行 22.2s / 29,596 行 8.8s |
| quote 5m 單日 dte60：IWM / XLE / AAPL / SPXW | 13.0s / 5.1s / 3.7s / 31.4s |
| quote、at-time 指定到期日、一個月 | 71–101s，比逐日 `*` 慢 |
| 股票 EOD SPY 2020 / 2021 / 2023H2 / 2024 | 拒（STANDARD）/ 拒（VALUE 股票）/ 可 / 可 |
| 指數 EOD SPX、VIX、XSP、DJX 2025 | 可；SPX、VIX 2023 拒（VALUE 指數）；RUT 2023 拒，2020 拒（PRO）；NDX 拒 |
| 利率 SOFR、TREASURY 2024 起 / 2024 以前 | 可 / 拒（FREE 只到 2024-01-01） |
| 日曆 2020、2024 | 可 |
| `option_list_expirations` SPX / RUT | 207 / 328 個到期日 |
| FB EOD 2021-03 / META EOD 2021-03 | 有資料 / 無資料：META 2022-06 以前要用 FB |

帳號：`options_subscription=1`（VALUE），`stock_subscription=0`、`index_subscription=0`（FREE）。
