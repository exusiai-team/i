# Agent Note: IB2 的下载代码集中到 download/，研究代码只调用不自写

Status: implemented

## Problem

下载脚本曾放在 IB2 根目录（6 个），入口和实现交叉依赖：

- dl_run.py、earn_dl.py、earn_dates.py 通过 sys.path 借用探索目录里的 sellput/explore/opt/data.py，探索目录一改名，根目录脚本就会断。
- yfinance 下载散在两处（opt/data.py 的 yf_daily、explore/_yf.py 的 yf_close / yfraw），数据根 DATA、CACHE、YF 在 margin.py、opt/data.py、_yf.py 各定义一次。
- dl_run.py（SYM:DTE 队列）与 dl_sellput.py（sellput 预下载）只是 thetadl 的包装，功能与 thetadl 命令行重复。

用户要求把下载数据的代码统一放进一个文件夹，规范调用方式。

## Decision

### 目录与职责

IB2/download/ 放全部下载代码，每个文件既能直接运行，也能被研究库导入：

- paths.py：IB2、DATA、EXTRA（`data/extra`，hive 根）、LOCAL（`data/local`，只留本机的 hive 根）、ENV，唯一的数据根定义，从 `__file__` 推出。
- hive.py：全部数据的布局与唯一读写入口，见 [IB2 全部数据一个 hive 布局](2026-10-20-ib2-data-hive-single-entry.md)。
- thetadl.py：ThetaData 的 option-eod / put-eod / option-oi / option-at-time / option-quote / events 命令行（期权可写 `SYM:DTE` 单独指定 max_dte），以及研究代码用的 load_range、load_cached。股票 / 指数 EOD 端点已删，见 [IB2 删已否机制与历史残留](../simplification/2026-10-23-ib2-purge-rejected-mechanisms-and-legacy.md)。
- thetaref.py：日历、到期日、利率等参考资料；futudata.py：富途 1 分钟 K 线；tdxclient.py：唯一的 ThetaData 联网客户端（thetadatadx，输出还原成官方 SDK 格式；2026-11-30 取代 thetadecode.py，见[换成 thetadatadx](../process/2026-11-30-thetadata-client-thetadatadx.md)）。
- ibdata.py：IB 历史 K 线（见 [IB 历史 bar](2026-09-25-ib-bars-any-contract-any-frequency.md)、[切块与限流](2026-09-26-ib-bars-fixed-chunks-serial.md)）。
- yfdata.py：只有 yf_daily（yfinance 日线，唯一的日线来源，命令行 `yfdata.py SYM ...`）与只读的 daily（按 `SPLITS` 还原成当时的真实成交价）；日内线用富途 `ohlc_1m`。
- earn.py：按固定的事件表（`sellput/explore/earn/_events.parquet`，不再由本脚本生成）直接调用 thetadl 的 `plan_events` 与 `Downloader` 下载事件期权盘口到 hive `option_events`。

IB2 根目录有 .env、AGENTS.md、CLAUDE.md、PERFORMANCE.md、RESULT.md、RESULT2.md、trials.csv，以及 download/、data/、scripts/、strategy/、sellput/、test/、temp/（各目录职责见 [IB2 目录分层](2026-09-28-ib2-layout-data-download-explore.md)）。预下载用 `thetadl.py option-eod SPXW:120 IWM:120` 与 `thetadl.py put-eod <标的...> --max-dte 45`，命令清单写在 IB2/AGENTS.md。

### 调用规范

- 任何模块使用下载代码时，先 `sys.path.insert(0, <IB2>/"download")`，再按模块名导入（`from paths import ...`、`from thetadl import load_range`）。download/ 内部模块互相导入时依赖脚本目录在 sys.path 上，不需要额外处理。
- 研究库不自己发请求、不自己写缓存：sellput/margin.py 与 options.py 调用 thetadl.load_range。opt/data.py 与 explore/_yf.py 只转引 paths、thetadl、yfdata 的名字，不含下载实现，这样约 60 个探索脚本的 `from data import yf_daily`、`from _yf import yfraw` 不用改。
- 单测在 IB2/test，路径指向 download/。

## Alternatives considered

- **做成 Python 包（`from download.thetadl import ...`）**：命名空间清楚，不需要 sys.path 插入。否掉的原因：download/ 的文件要能直接 `python download/thetadl.py` 运行；做成包后脚本内部互相导入要么改成 `python -m`，要么再加路径判断，而整个仓库的约定本来就是 sys.path 插入加模块名导入。
- **保留根目录脚本，只把实现挪进 download/，根目录留转发壳**：旧命令还能用。否掉的原因：根目录会同时有壳和实现两套入口，用户明确要求放进同一个文件夹；旧命令只是换成 `download/` 前缀。
- **逐个改掉约 60 个探索脚本的导入，删除 opt/data.py 与 _yf.py**：不留转引层。否掉的原因：两个转引模块不含下载实现，已经满足"下载代码只在一处"；批量改探索脚本收益小，还会让历史复现命令失效。
- **保留 dl_run.py、dl_sellput.py 作为预设队列**：习惯的命令不变。否掉的原因：它们只是 thetadl 参数的固定组合，thetadl 命令行支持 SYM:DTE 后，一条命令就能写全。

## Consequences

- **收益**：下载代码和数据根各只有一处，研究代码与探索代码对下载实现的依赖方向一致（研究 → download，不再反向借用探索目录）。新增下载源时只需要在 download/ 加一个模块，并在 `hive.LAYOUT` 登记它的数据集（数据根仍只在 paths.py 定义）。
- **代价与已知上限**：旧命令 `python IB2/thetadl.py`、`python IB2/dl_run.py SYM:DTE` 要写成 `python IB2/download/thetadl.py ...`。opt/data.py 与 _yf.py 是转引层，读代码时要多跳一层。模块名（paths、yfdata、earn）靠 sys.path 查找，若别处出现同名模块并排在前面会被误导入；目前 IB2 与 IB 目录里没有同名文件。
- **重访条件**：需要把 download/ 打包给 IB2 以外的项目使用时，改成真正的 Python 包。

## Verification

- 离线：`python -B -m unittest discover -s IB2/test -p 'test_*.py'` 与 `-s IB2/sellput` 全过。
- grep 检查：IB2 与 IB 目录里没有代码从 IB2 根导入 thetadl、ibdata、earn_dl、earn_dates。
- 真实缓存只读冒烟：禁止创建客户端时，options.load_put_eod 与 margin.load_daily 能经 download/ 读出缓存（数量见 [研究入口统一决定](2026-09-30-thetadata-research-load-range.md)）。

相关：[IB2 目录分层](2026-09-28-ib2-layout-data-download-explore.md)、[FREE 单请求流水线](../process/2026-09-29-thetadata-free-serial-pipeline.md)、
[ThetaData 原始存储](2026-09-30-thetadata-raw-storage-read-views.md)。
