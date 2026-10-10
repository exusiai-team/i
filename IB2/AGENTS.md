# IB2 推进规范

本文是 IB2 怎么推进任务的唯一正本，人和 agent 都按这里做。策略结果在 [RESULT.md](RESULT.md)。
规则只写现行的一版；为什么这样定，见各条后的链接或对应 issue。改规则时，在 issue 里记下决定，并在同一个 PR 里改本文件。

## 一、信息去哪

| 信息 | 写在哪 | 写什么 | 不写什么 |
|---|---|---|---|
| 推进规范 | 本文件 | 现行的流程、口径、门槛、代码与目录规范 | 历史、推导、被否的规则 |
| 结果汇总 | [RESULT.md](RESULT.md) | 榜单、各策略的设定与结果、已否方向索引 | 门槛定义、试错过程 |
| 探索过程 | issue | 每轮的思考、反问、事先登记的判定规则、数字、试错、否决 | 定论的唯一出处（定论要进本文件或 RESULT.md） |
| 单次改动 | PR + 阶段 commit | 改了什么、结果怎么变、怎么验证，链回 issue 记录编号 | 长篇推导 |
| 归档 | `.agents/notes/` | issue 收尾时用 write-notes-like-deepseek 写的复盘：结论、被否方案、规则变化 | 进行中的探索 |
| 代码用法 | 各目录 README（如 [scripts/README.md](scripts/README.md)、[sellput/README.md](sellput/README.md)） | 代码在哪、怎么跑、怎么复现榜单 | 结果数字 |

Claude 本机 memory 只放个人偏好，不放项目规则；项目规则一律写在本文件。

## 二、推进流程

1. **开 issue。** 写清目的和做法。issue 正文只写当前状态，随时改；每一轮的过程按"记录 N"写在评论里。
2. **开 base 分支。** 从 `main` 切 `i<N>/base`（N 是 issue 号），开一个总 PR（base → `main`，草稿）。#41 的 base 是历史上的 `dev`。
3. **每轮探索：**
   - 从 base 切 `i<N>/r<k>-<slug>`，PR 指向 base；
   - 每完成一个阶段节点（脚本跑通、得出结论、修完 bug、改完文档）就 commit 并 push，commit message 写对应的 issue 记录编号；
   - 结果写进 issue 评论，PR 正文写实施和验证，两边互相链接；
   - 结论影响榜单或规则时，同一个 PR 改 RESULT.md 或本文件；
   - 落后于 base 时 `git rebase`，用 `--force-with-lease` 推；合进 base 用 squash。
4. **收尾，等用户确认合并 base 后：**
   - 按 write-notes-like-deepseek 把整个 issue 的精华写成一篇 `.agents/notes/` 笔记，跑完 skill 的校验脚本；
   - 总 PR 用一条简短的 commit squash 合进 `main`；
   - 关闭 issue，附笔记链接。
5. **用户说"在 temp 里跑"：**
   - 指 `IB2/temp/<name>`：一个 git worktree，`IB2/data` 用目录联接指回本机原始数据；
   - 结果开新 issue 汇报；
   - 删 worktree 前先 `cmd /c rmdir` 拆掉联接，不能直接 `rm -rf`。

Git 约定：
- 仓库只允许 squash 合并，不产生 merge commit；
- PR 标题写 `type(scope): #N 第k轮——摘要`，type 取 feat / fix / refactor / test / docs / explore / data；
- `main` 只接受 base 分支的总 PR 和与探索无关的小修（如下载器）；合并由用户决定。

## 三、探索方向

- **目标**：收益增大、回撤降低。收益增大、回撤也加深时，只要 Calmar 更高也鼓励；靠降低收益换来的 Calmar 提高不算进步（[笔记](../.agents/notes/implemented/process/2026-10-09-exploration-objective-calmar-gate.md)）。
- **做法**：自己深挖细节、找更好的策略，而不是对齐文书。只在真正需要用户拍板时才问。
- **不要重做**：[RESULT.md 已否方向](RESULT.md#已否方向)里否掉的方向，除非有新数据或新机制，并在 issue 里写明为什么重开。
- 当前在做的方向见进行中的 issue。

## 四、数据与口径 L

口径是"怎么比"，所有策略都按同一个口径报数，才能放在一张榜上比。怎么开仓、选哪些标的、用什么门槛、要不要提前平仓，都属于策略本身，可以自由探索，不写在这里。现行各档的具体做法见 [RESULT.md 现行做法](RESULT.md#现行做法)。

| 项 | 规定 |
|---|---|
| 数据 | 只用真实报价：期权用 ThetaData 盘口，标的和指数用 IB、ThetaData、yfinance 的真实行情。数据覆盖会随下载增加，以 `data/` 里实际有的为准。一个策略要的数据在窗口起点还没有，就从有数据的那天起算，并在 RESULT.md 写明 |
| 窗口 | 以 `scripts/spec.py` 为唯一定义：IS 用来选参，OOS 是固定的样本外，全段 = IS 起点 → `DATA_END`。代码一律从它取，不手写日期。各段都从 $25k 重新起步 |
| 可执行 | 只用决策时刻已经知道的信息 |
| 成交 | 往实盘靠拢，由框架统一执行，策略只决定下什么单：市价单按下单时刻的真实报价对手价成交（卖按 bid、买按 ask）；限价单只有真实报价触及限价时才按限价成交，没触及就不成交。没有下单时刻的报价时，策略可以声明退回当天 EOD 盘口按同样规则成交，框架给这些成交打标记、在报告里列出占比；没声明就拒单 |
| 费用与到期 | 佣金 $0.65/张/腿/次；到期结算按 IBKR 的实际规则，不能假设账户承接不了的行权会自动消失 |
| 账户 | $25,000 起，整数张，不算闲置现金利息；另报 $1M 一列，作参考 |
| 指标 | 年化、最大回撤（逐日净值）、Calmar、Sharpe（逐日净值，rf = 0、一年 252 天，没有持仓的日子记 0 收益）、最差一天、最差月；尾部情景报同跌 3% / 12% 的在场亏损 |

数据纪律：
- **只用真实报价。**不用合成或模型定价的期权数据；"长历史压力测试"（真实标的涨跌 + 样本中位数的行权价、宽度、权利金）也算合成，禁用。尾部只能分开报"到期损益公式"和"标的真实跌幅次数"，不合成净值。
- 回测更好的原因如果是数据缺失，就不算改进。先查数据覆盖。
- 下载规则：
  - 本机只开一个 ThetaData 下载进程，在后台跑；
  - `--max-dte` 设成研究实际要的最长到期，宁可一次下一个宽集合（call+put、最大 dte），小集合就能从本地派生；
  - 不为提速加 `--strike-range` 或 `--workers`，前者实测更慢；
  - 股票 EOD 用 `--chunk year`。
  - 下载器的设计见[下载器笔记](../.agents/notes/implemented/process/2026-09-29-thetadata-free-serial-pipeline.md)。

## 五、怎么判

### 1. 唯一的硬规矩：算不算进步

新方案和对照（被改的那一档，或总览里尾部相近的现行档）在口径 L 上比，满足下面任一条就算进步：
- **年化更高，回撤不更深**；
- **年化更高，回撤更深，但 Calmar 更高**。

靠降低收益换来的 Calmar 提高不算进步。比较用全段 $25k 的年化、最大回撤、Calmar，数字由 `python -m scripts evaluate` 产出（旧链的 `sellput/explore/intraday/s26_spec.py` 只作历史对照）。
算进步的方案进榜，由用户决定要不要换默认档；不算进步的方案记在 issue 里，并在 RESULT.md 已否方向加一行。

### 2. 亮点：有就点名

下面这些都不是门槛，是加分项。满足哪几条，就在 issue 记录和 PR 正文里逐条点名；没满足的也照实写：
- OOS 也更好（年化更高，或回撤更浅）；
- $1M 本金下也成立；
- 同跌 12% / 同跌 3% 的在场亏损不更深；
- 有与样本无关的理由（成本、尾部机制、执行可行性、税务等）；
- 不靠单笔：去掉最好的一笔或最好的一周后仍然更好；
- 向前滚动也成立：比例、参数如果是在数据上挑出来的，按向前滚动（只用过去的数据选、在下一段检验，折定义在 `scripts/spec.py` 的 `FOLDS`，策略实现 `select(train)` 后由评估自动跑）报的成绩也优于对照；
- 统计上站得住：IS 逐周收益差的配对置信度高，按试验次数打折（DSR）后仍高；
- 逐年稳定：多数年份不差于对照。

RESULT.md 的总览按全段 Calmar 排。评估方法与公式见[评估规范](../.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md)。

### 3. 记录要求

- 每个试过的变体都登记进 `IB2/trials.csv`，零结果也登记，变体数用于 DSR 打折；`python -m scripts evaluate` 自动登记。
- 看过 OOS 的事实照记。

## 六、禁止事项

- 用合成期权数据，跑长历史压力测试。
- 用 `scripts/spec.py` 窗口以外的数据做评估；在策略或评估代码里手写日期、费用等口径字面量。
- 新策略、新评估绕开 `IB2/scripts` 框架另写回测引擎。
- 在别的窗口、条件下报主结论，同时维护多个口径。
- 把项目规则写进 Claude memory 或临时目录。
- 产生 merge commit；未经用户确认就合进 `main`，或批量删除、移动 `data/`。

## 七、代码规范

### 1. 回测与评估一律走 `IB2/scripts`

框架（`engine/`）只管日期、数据、成交、到期、账户和产出格式，策略是 `strategies/` 下的插件，评估流水线在 `evaluate/`；用法见 [scripts/README.md](scripts/README.md)。
口径常量只从 `scripts/spec.py` 取。新代码按 TDD：先写测试、跑红，再写实现、跑绿，每层完成就 commit。`sellput/explore/` 是旧链，只读参考。

### 2. 高负载代码（降复杂度、控内存、提速度）

适用于 IB2 里所有读大数据、建缓存 / 面板、跑回测网格的代码，新写的和改动的都按这里做。
理由与实测见[高负载代码规范笔记](../.agents/notes/implemented/process/2026-10-09-high-performance-code-rules.md)。

| 触发 | 必须这样做 | 不要这样做 |
|---|---|---|
| 动手优化之前、改完之后 | 统一用 pyinstrument 剖析（`Profiler()` 包住要测的调用，或 `pyinstrument 脚本.py`），从调用树里最大的几块下手；改完再剖一遍，确认热点挪了地方 | 凭直觉猜瓶颈；混用 cProfile 等其它剖析器 |
| 写或优化 polars 代码之前 | 查当前版本（`python -c "import polars; print(polars.__version__)"`）和最新文档 docs.pola.rs，先找有没有现成的惰性 / 流式接口（`scan_*`、`sink_parquet`、`collect(engine="streaming")`、`collect_batches`、`partition_by`、`rle_id`、`replace_strict` 等），用 `LazyFrame.explain()` 看过滤有没有下推 | 凭记忆写旧 API；手写 Python 循环去做 polars 一个表达式能做的事 |
| 读 Parquet / ThetaData 原始数据后要过滤、选列 | `pl.scan_parquet` 或 `thetadl.load_cached(..., lazy=True)`，先接 `filter` / `select` 再 `collect`；过滤只引用这张表自己的列，外部映射（收盘价等）用 `replace_strict` 变成列，保证条件能下推到读文件；排序放在过滤之后 | `read_parquet` / 先 `collect` 整月再过滤；先 `join` 再按 join 进来的列过滤（挡住下推）；在过滤之前排序（排序挡住下推，整段数据先排一遍） |
| 一次要处理的数据可能上 GB（如 SPY 1 分钟报价一个月） | 按时间分块读（块大小做成参数，docstring 写实测的时间 / 峰值内存），块内 `collect(engine="streaming")`；块按时间先后拼接，块内排序即全局有序 | 整月一次读进来再全局排序 |
| 循环里按日期 / 键取子集 | 先 `partition_by(..., as_dict=True)` 或 dict 建索引，循环里 O(1) 取 | 每次循环对整表 `filter`（O(次数 × 行数)） |
| 按组逐个 Python 循环填数组 | 一次算分组边界，向量化写进二维数组（`arr[gid, col] = ...`），前向填充等也按矩阵做 | 每组 `np.full` + 逐组赋值 |
| 同一派生结构被反复查询（行权价列表、到期列表、某天某到期的链、逐腿盘口） | 构建时预计算一次，或按键 memo（设上限，如 `opt.bt.Book._cached`），返回值只读 | 每次调用重新扫描全部键 / 重新过滤整天的表 |
| 逐元素数值迭代作用在上百万元素（IV 二分、Black-76） | 不随迭代变的量提到循环外；超过约 2^18 个元素分块交给 `ThreadPoolExecutor`（numpy / scipy ufunc 放开 GIL）；热循环里直接写公式（`norm.pdf` → `np.exp(-x**2/2.0)/√(2π)`）；逐位核对 | 换收敛更快但数值不同的算法（下游面板、榜单全得重跑）；热循环里调 `scipy.stats` 分布对象；不量就把小数组循环并成大矩阵（会出缓存变慢） |
| 面板 / 缓存是 dict 套 dict 的大 pickle，消费方只用其中几格 | 存列式 Parquet（一行一条记录，数组用 List 列，按键排序、带原行号列保序），按键惰性读，读过的留在进程里（`ab_xasset/panel_io.py`） | 每个进程 `pickle.loads` 整份 |
| 研究面板只用到一部分维度（分钟、开仓时点、流） | 用环境变量 / 参数只建要用的部分（如 `ISIG_MINS`、`S9_ENTRIES`），默认仍是全量 | 为一个结论重建全部维度 |
| 多进程 | 先改算法再加进程；进程数 × 每进程常驻内存（含 `lru_cache` 的大帧，`maxsize` ≤ 2）不超过空闲内存（本机约 6 GB）；用 spawn | 盲目加进程；`lru_cache(maxsize=None)` 缓存月度大帧 |
| 任何性能改写 | 逐位核对改前改后输出（`DataFrame.equals`、`np.array_equal(..., equal_nan=True)`），并报告改前改后耗时与峰值内存（`psutil` RSS）；核对脚本放 `sellput/explore/` 内，用完删除 | 只看"跑得通"；不核对就替换缓存 |

## 八、目录规范

新增或移动文件前先看这里。决定与理由见
[目录整理笔记](../.agents/notes/implemented/architecture/2026-09-28-ib2-layout-data-download-explore.md)、
[下载代码集中到 download/](../.agents/notes/implemented/architecture/2026-09-30-ib2-download-folder.md)、
[ThetaData 原始存储与读取视图](../.agents/notes/implemented/architecture/2026-09-30-thetadata-raw-storage-read-views.md)。

### 约束范围

`sellput/explore/` **内部**怎么摆（子目录、中间结果、预处理缓存、日志）不做硬性约束。
其余位置（`IB2/` 根、`download/`、`data/`、`test/`、`sellput/` 除 `explore/` 以外）必须按下面组织。

### 目录布局

```
IB2/
  .env                 THETADATA_API_KEY 等（不入库）
  AGENTS.md CLAUDE.md  推进规范（本文件；CLAUDE.md 只引用它）
  RESULT.md            策略结果汇总
  trials.csv           试验登记表（DSR 打折用的变体数）
  scripts/             统一回测框架与评估流水线（engine/ strategies/ evaluate/ tests/，见 scripts/README.md）
  download/            全部下载代码（脚本可直接运行，也被研究库导入）
    paths.py           数据根：IB2、DATA、THETA、THETA_EXTRA、THETA_LEGACY、IB_DATA、YF、ENV（唯一定义处）
    thetadl.py         ThetaData 原始下载；研究代码用 load_range()/load_cached() 内存投影 → data/theta/raw/
    ibdata.py          IB 历史 K 线                                                          → data/ib/
    yfdata.py          yfinance：yf_daily / yf_close / yfraw 日线，earnings 财报日期          → data/yf/
    earn.py            财报事件表（explore/）+ 原始事件期权盘口（经 thetadl events）          → data/theta/raw/earn/
  data/                只放从数据源下载的原始数据（见下；不入库）
  temp/                本地临时 worktree 与草稿（不入库，见二.5）
  test/                download/ 的离线单测（另有 test_theta_raw_refresh.py 测 explore/theta_raw_refresh）、
                       接口试用 notebook 及其样例数据（futu.parquet、ib.parquet）
  sellput/             sell put / put spread 研究：库（margin.py、options.py、spread.py）、notebook、单测、
                       README.md（代码在哪、怎么跑、怎么复现榜单；结果写 RESULT.md）
    explore/           全部探索（不约束内部）：spread/ soxl_timing/ weekend/ opt/ ab_xasset/ intraday/
                       theta_raw_refresh/ theta_benchmark/ theta_value/
```

常用下载命令（在 `IB2/` 目录运行，`--plan` 只列计划不联网）：

```
python download/thetadl.py option-eod SPXW:60 VIX:120 IWM:50          # 期权 EOD，每个标的单独 max_dte
python download/thetadl.py put-eod SOXL TQQQ QQQ SPY IWM NVDA TSLA --max-dte 45   # sellput 的 put 缓存
python download/thetadl.py stock-eod SOXL TQQQ QQQ SPY IWM NVDA TSLA  # 股票 EOD（按自然年）
python download/yfdata.py earnings && python download/earn.py         # 财报日期 → 财报事件期权盘口
python download/yfdata.py intraday IWM SPY                            # 含盘前盘后的 1h / 5m / 1m 线（yfinance 滚动窗口，合并累积）
# Value 订阅（--tier value 或 THETADATA_TIER=value；2020 起、2 并发），盘中端点必须给 max_dte：
python download/thetadl.py option-quote SPY:10 --tier value --newest-first --cache data/extra/theta/raw          # 全天 1 分钟 NBBO
python download/thetadl.py option-quote RUTW:10 --window 1500-1600 --tier value --cache data/extra/theta/raw   # 只要尾盘
python download/thetadl.py option-at-time QQQ:10 --times 1550 1600 --tier value --cache data/extra/theta/raw
python download/thetadl.py option-oi SPY:50 --tier value --cache data/extra/theta/raw
```
默认 `--cache data/theta/raw` 时，`load_range` / `load_cached` 也读同标的的 `data/extra/theta/raw/<SYM>/`。

### data/：先按来源，再按标的

| 路径 | 内容 | 写入者 |
|---|---|---|
| `data/ib/<SYM>_<bar>_<start>_<end>.parquet` | IB 历史 K 线 | `download/ibdata.py` |
| `data/theta/raw/<SYM>/<SYM>_eod_dte<N>_<YYYYMM>[_partial].parquet` | SDK 完整原始期权 EOD，call+put | `download/thetadl.py option-eod` |
| `data/theta/raw/<SYM>/<SYM>_put_eod_dte<N>_<YYYYMM>[_partial].parquet` | SDK 完整原始 put EOD，保留 right 等全部列 | `download/thetadl.py put-eod` |
| `data/theta/raw/<SYM>/<SYM>_stock_eod_<YYYYMMDD>_<YYYYMMDD>[_partial].parquet` | SDK 完整原始股票 EOD，按自然年；365 天限制时串接响应，不改列和类型 | `download/thetadl.py stock-eod` |
| `data/theta/raw/<SYM>/<SYM>_oi[_sr<N>][_put\|_call]_dte<N>_<YYYYMM>.parquet` | SDK 完整原始每日持仓量（06:30 ET 发布，反映前一交易日） | `download/thetadl.py option-oi` |
| `data/theta/raw/<SYM>/<SYM>_at<HHMM>[_put\|_call]_dte<N>_<YYYYMM>.parquet` | SDK 完整原始某一美东时点的最后 NBBO，逐日请求、按月成文件 | `download/thetadl.py option-at-time` |
| `data/theta/raw/<SYM>/<SYM>_quote_<interval>_<HHMM>-<HHMM>[_sr<N>][_put\|_call]_dte<N>_<YYYYMM>.parquet` | SDK 完整原始盘中 NBBO（Value 最细 1m，时间窗含两端），逐日请求、按月成文件 | `download/thetadl.py option-quote` |
| `data/extra/theta/raw/<SYM>/` | Value 订阅期补下的原始数据（2020 起），文件名同上；同步到 HF bucket `silverwolf-x/i` 的 `extra/` | `download/thetadl.py --tier value --cache data/extra/theta/raw` |
| `data/theta/raw/earn/` | 财报事件期权 EOD 原始响应；事件清单在 `sellput/explore/theta_raw_refresh/_events.parquet` | `download/earn.py`（经 `thetadl.py events`） |
| `data/theta/<SYM>/`、`data/theta/earn/` | 迁移前 slim/derive 历史快照；不可还原为原始数据，只读保留，不作为新接口回退 | 无新写入；未经用户确认不批量删除/移动 |
| `data/yf/<TICKER>.parquet`（`^` 换成 `_`） | yfinance 日线，未复权 + adj | `download/yfdata.py` 的 `yf_daily` |
| `data/yf/adj_<SYM>.parquet`、`data/yf/raw_<SYM>.parquet` | yfinance 复权收盘 / 不复权日线 | `download/yfdata.py` 的 `yf_close` / `yfraw` |
| `data/yf/earnings.parquet` | 财报日期 | `download/yfdata.py earnings` |
| `data/yf/<TICKER>_<1h\|5m\|1m>_ext.parquet` | yfinance 含盘前盘后的日内线（美东时间、未复权）；滚动窗口，每次下载按时间戳合并累积 | `download/yfdata.py intraday` 的 `yf_intraday` |

`_partial` 旁边的 `.progress.json` 是覆盖水位（确认到哪天），与 `_partial` 成对保留；`.nodata` 是"该块确认无数据"标记；
`.gaps.json` 列出盘中块里因服务端数据损坏而跳过的（日期、到期日、单边、行权价），其余数据完整。
ThetaData 下载层必须原样保存 SDK 返回的全部列、类型、值、空值和行序，不得删列、改名、转换、排序、去重或写派生子集。
落盘一律 Parquet zstd level 19（`thetadl.PARQUET`）；之前写的文件用 `sellput/explore/theta_value/recompress.py` 改写。
`load_range()` / `load_cached()` 仅在内存将 created（盘中端点为 timestamp）转为 date / minute、转换 expiration/right、选择 DTE/right/区间/时间窗及研究列。
原始超集可被读取复用，但不生成 put/dte 子集文件。`load_range(raw=True)` 返回所选原始行的完整供应商列；
`download=False` 严格离线且缺覆盖时报错；`load_cached` 只读已有覆盖，适用于允许历史缺口的探索。
旧数据重新下载及逐值校验：`python -B sellput/explore/theta_raw_refresh/refresh.py`；清单、进度、日志不进入 data/。

### 规则

1. **`data/` 只放数据源下载的原始数据。** 加工结果、pickle 缓存、回测输出、手工整理的表都不进 `data/`，放在产生它的探索目录内部。
   新数据源在 `data/` 下新开一个来源目录，同一来源内按标的分子目录。
2. **下载数据的代码只放在 `IB2/download/`**，docstring 写明输出到 `data/` 的哪个位置。
   研究库可以有"缺了就下载"的函数（如 `sellput/options.py`），但必须调用 `download/` 里的函数（如 `thetadl.load_range`），
   不在研究库里自己发请求、自己写缓存。`sellput/explore/opt/data.py`、`sellput/explore/_yf.py` 只转引 `download/`。
3. **数据根只在 `download/paths.py` 定义**（从 `__file__` 推出），其它模块先
   `sys.path.insert(0, <IB2>/"download")` 再导入：`from paths import DATA, THETA, IB_DATA, YF, ENV`。
   `THETA` 指向 `data/theta/raw`，`THETA_LEGACY` 仅指迁移前目录；研究代码不可从 legacy 回退。
   `sellput/margin.py` 的 `DATA`、`IB_DATA`、`CACHE`（= `THETA`）与 `opt/data.py` 的 `CACHE`、`YF` 都是从这里转引的别名。
4. **每次探索结束就清理外层残留。** `IB2/` 根、`download/`、`data/`、`test/`、`sellput/`（除 `explore/`）里不留备份目录（`.bak`）、
   下载日志、排队脚本、一次性整理脚本、`__pycache__`。临时文件只能放在 `sellput/explore/` 内部或 `IB2/temp/`。
5. **ThetaData 同一账户的在途请求数受订阅档限制（FREE 1、VALUE 2），本机只开一个下载进程。** 档位用 `--tier` 或环境变量
   `THETADATA_TIER` 声明（默认 free），决定历史起点和请求槽数。移动或改写 `data/theta/` 前，先确认没有下载进程在跑
   （`data/theta/.thetadl.lock` 是操作系统文件锁，文件常驻、不会删除，文件存在或里面有 PID 都不代表有进程在跑；
   要看有没有 thetadl / python 下载进程。另有跨进程请求槽 `%TEMP%/thetadata-request.<i>.lock`，i = 0..N-1）。
6. **`data/`、`temp/` 不入库，删了不可恢复。** 批量删除或移动前先向用户确认。

## 九、工具规则（trigger → do → don't）

仓库根的 `AGENTS.md` 不入库，所以工具规则写在这里。

### Waiting for long-running jobs
- If a job may take more than ~30s, run it in the background and redirect all
  output to a log, ending with an explicit exit marker:
  `some_command > run.log 2>&1; echo "EXIT_CODE=$?" >> run.log`
- To react while it runs, use **Monitor** on that log and act only when it emits an event:
  `tail -n 0 -F run.log | grep --line-buffered -iE "EXIT_CODE=|error|exception|traceback|fatal|failed"`
- If you only need the final result, skip Monitor and wait for the
  background-task completion notification.
- NEVER use `sleep N` to wait for a job. NEVER poll with `sleep; ls`,
  `sleep; tail`, or by re-running the job.
- Judge completion by the log, not by files appearing in an output folder.
- Check `EXIT_CODE` before reporting success.

### Reading and finding files
- Read a file → **Read**. Not `cat`, `head`, `tail`, `less`.
- Find files by name → **Glob**. Not `find`, `ls -R`.
- Search file contents → **Grep**. Not `grep` or `rg` via Bash.
- Find definitions / references → **LSP** if available, otherwise **Grep**.
- Exception: `tail -F ... | grep --line-buffered ...` inside a **Monitor** command
  is allowed, because it streams live output.

### Changing files
- Small change to an existing file → **Edit**. Not `sed`, `awk`, `echo >>`.
- New file or full rewrite → **Write**. Not heredoc (`cat > file <<EOF`).
- Jupyter notebooks → **NotebookEdit**. Never edit `.ipynb` JSON by hand.
- Always **Read** a file before editing it.

### Bash is only for
- Running programs, scripts, tests, builds, git, and package managers.
- About to use Bash to read, search, or edit files? Stop and use the dedicated tool.

### When unsure
- Ambiguous requirement or destructive action (delete files, overwrite results,
  force push, drop data) → **AskUserQuestion** before acting. Do not guess.
- Never claim a task is done without verifying it (run it, test it, or check the output).
