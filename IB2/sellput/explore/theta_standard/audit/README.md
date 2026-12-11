# bucket 逐日缺失核查（#10，2026-12-10）

纯云端读 HF bucket `silverwolf-x/i` 的 `extra/`，找出每个文件缺的交易日并逐条归因，生成 theta-repair 的补数清单。
在本目录下按顺序跑（`uv run --no-project --with huggingface_hub --with pyarrow --with polars --with exchange_calendars --with "httpx[http2]" python -I <脚本>`），中间文件都写在当前目录，不入库：

1. `listing.py` → `listing.json`：列全部文件（Hub API 配额，约 30 次请求）。
2. `ascan.py [并发 96] [resolve 每秒 12]` → `days.jsonl`：逐文件读文件尾元数据，只对中间夹着交易日的跨天行组再取 date 列块；
   HTTP/2 多路复用，resolve 按令牌桶限速（HF Resolvers 配额每 5 分钟 5,000 次，theta-repair 也要用）。可续跑，按（路径，大小）跳过已读的。
   2.3 万个文件约 30 分钟。请求数 = 文件数 + 需读的跨天行组数。
3. `rf.py` 是同步版 Range 读取（下面几个脚本用）；`ref.py`、`exp_eod.py`、`gaps.py`：到期日清单（ref 没有的 13 只从 EOD 读）、全部 `.gaps.json`。
4. `classify.py` → `classified.json`：每个（文件，日）给原因；完整的文件用二分数交易日直接跳过，只有缺日的文件才逐日找。
5. `eodvol.py`、`eodexp.py`（读 `classified.json` 里候选的 EOD 年文件：当天全链成交量、当天已挂牌的最近到期日），
   另需 `yf_splits.txt`（yfinance 拆股记录，一行"代码 日期 比例, …"），再跑一遍 `classify.py`。
6. `getrem.py` 取 bucket 当前清单，`targets.py` → `targets.new.json`：真缺一天一条，与 bucket 当前清单比对后替换 `repair_targets.json` 与 `_meta/repair/remaining.json`。
