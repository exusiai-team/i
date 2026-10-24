# Agent Note: IB2 目录分三层——data/ 只放下载原始数据，下载代码在 download/，探索全部进 sellput/explore/

Status: implemented

## Problem

IB2 曾有三份数据目录：`IB2/data`（IB K 线）、`IB2/opt/data`（ThetaData call+put、yfinance、财报）、`IB2/sellput/data`（ThetaData put + 股票 EOD），
另有散在 `sellput/explore/` 根上的 yfinance 缓存、未走完月份的 put 报价和 1.5 GB pickle；下载脚本分散在 `opt/`、`sellput/explore/` 两处，
外层残留 `.bak/`、下载日志、`tests/`、`__pycache__`。

结果是：同一个标的的原始报价散在两处；要找某份数据是谁下的、能不能删，得读代码才知道；外层越积越乱。
策略总结也有两份（`sellput/NOTE.md` 与 `sellput/explore/opt/README.md`），已经在样本长度、EOD 时刻上互相矛盾。

## Decision

IB2 分三层，规范写在 [`IB2/AGENTS.md`](../../../../IB2/AGENTS.md)（`IB2/CLAUDE.md` 用 `@AGENTS.md` 引入）：

- **`IB2/download/`**：全部下载代码，数据根只在 `download/paths.py` 定义。位置与调用规范见
  [下载代码集中到 download/](2026-09-30-ib2-download-folder.md)。
- **`IB2/data/`**：只放从数据源下载的原始数据，全部按 hive 分区（`<数据集>/underlying=<SYM>/[year=/[month=/]]<文件>`），读写只经 `download/hive.py`；不入库。
  - `data/extra/`：与 HF bucket 的 `extra/` 逐路径一致。期权 `option_eod` / `option_oi` / `option_quote_<iv>` / `option_at` / `option_events`、富途 `ohlc_1m`、yfinance 日线 `yf_daily`，以及平铺的 `ref/`（日历、到期日、利率）。
  - `data/local/`：只留本机的数据（IB K 线 `ib_<bar>`），布局相同，不同步 bucket。
  - 各数据集的分区深度、文件名与写入者见 [IB2 全部数据一个 hive 布局](2026-10-20-ib2-data-hive-single-entry.md)。ThetaData 原样保存、读时生成视图的规则见 [ThetaData 原始存储](2026-09-30-thetadata-raw-storage-read-views.md)。
- **`IB2/scripts/`**：统一回测框架与评估流水线（`engine/`、`plugin/`、`evaluate/`、`tests/`、口径常量 `spec.py`）；`results.csv` 是 RESULT.md 总览的来源，`_cache/`（分钟快照、回测结果）不入库。见[统一回测框架](2026-10-10-ib2-scripts-unified-backtest-framework.md)。
- **`IB2/strategy/`**：策略，一个策略一个 py 文件，框架按文件自动发现。
- **`IB2/temp/`**：本地临时 worktree 与草稿，不入库（`.gitignore` 的 `/IB2/temp/`）。
- **`IB2/sellput/explore/`**：全部探索，内部怎么摆（子目录、中间结果、预处理缓存、日志）不做硬性约束。
  原 `IB2/opt/` 整体在这里成为 `opt/`，因为它研究的也是 put 价差，属于 sellput 范畴。
  手工整理的表（如 FOMC 日历 `events.parquet`）和加工缓存（`_cache/*.pkl`、`opt/_enriched/`、`opt/out/`）都放在探索目录里，不算下载数据。
- **策略汇总只有一份**：结果、各档设定和已否方向汇总在 [`IB2/RESULT.md`](../../../../IB2/RESULT.md)（总览由 `scripts/results.csv` 生成）；`IB2/sellput/README.md` 只写 sellput 代码在哪、怎么跑、怎么复现榜单，不放结果数字。
  推导、证据表、试错和否掉的方案写在对应笔记里，RESULT.md 链接过去。只留一份、且不放细节，是为了细节只有一处，避免再次漂移。
- **外层禁止残留**：`IB2/` 根、`download/`、`data/`、`test/`、`sellput/`（除 `explore/`）不留备份目录、下载日志、排队脚本、一次性整理脚本、`__pycache__`。
  每次探索结束时清理；临时文件只能放在 `sellput/explore/` 内部或 `IB2/temp/`。

explore 子目录脚本在 import 前把 `explore/` 加进 `sys.path`，输出写 `HERE / ...`（脚本所在目录），不依赖当前目录。
共用的 yfinance 入口在 `explore/_yf.py`（转引 `download/yfdata.py`），子目录之间不互相 import。

## Alternatives considered

- **加工缓存也放 `data/derived/`**：好处是"所有数据一处找"，`du data/` 就是全部磁盘占用。
  否掉：用户要求 `data/` 的语义是"可从数据源重新下载的原始数据"。混进加工结果后，删不删、重建不重建就说不清了。加工物跟着产生它的探索走。
- **新建顶层 `IB2/explore/`，`opt/` 与 `sellput/` 平级放进去**：两个研究对称。
  否掉：用户认定 opt 属于 sellput 研究范畴，放到 `sellput/explore/opt/`。
- **保留整理清单与回滚脚本（`_reorg_*.tsv`）**：没有 git 时这是唯一的撤销手段。
  否掉：用户要求外层零残留。

## Consequences

- **收益**：
  - 每个标的同一类原始数据只在 `data/extra/<数据集>/underlying=<SYM>/` 一处。
  - `data/` 可以整体备份，也可以放心重下；删掉 `sellput/explore/` 里任何缓存都不丢原始数据。
  - 外层结构可以机械检查。
- **代价与已知上限**：
  - `opt/data.py` 用 `HERE.parents[2]`、`_yf.py` 用 `parents[2]` 定位 IB2；目录再挪深浅时这两处要同步改。
  - `data/`、`temp/` 不入库，删了不可恢复，批量删除或移动前要先问用户（AGENTS 八.6）；探索的中间产物（日志、剖析输出、json、中间 parquet / pickle）也不入库。
  - yfinance 拿不到已到期超过约一周的期权历史，不能当期权回测数据源（原 `IB2/tests/` 唯一一份联网测试的结论）。

## Verification

- 在 `IB2/` 下 `python -m unittest discover -s test`、`-s sellput` 与 `-s scripts/tests -t .` 离线全过。
- 在 `sellput/explore/opt/` 下：`data.load('IWM', 50)` 与 `books.enriched('IWM', 50)` 行数一致。
- 外层检查：`ls -a IB2` 只有 `.env AGENTS.md CLAUDE.md PERFORMANCE.md RESULT.md RESULT2.md trials.csv`，以及 `data/ download/ scripts/ sellput/ strategy/ temp/ test/`（外加本地工具生成的 `.ruff_cache`）；`data/` 下只有 `extra/ local/`。
