# IB2 推进规范

You are the owner and long-term maintainer of this codebase, and its design is up to you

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
2. **开 base 分支。** 从 `main` 切 `i<N>/base`（N 是 issue 号），开一个总 PR（base → `main`，草稿）。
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
- 不开长期分支（`dev` 已于 2026-10-30 以一次性 merge commit 并入 `main` 后退役，逐条历史见 tag `archive/dev-2026-10-30`）；实盘代码的分支、tag、hotfix 规矩见 [live/README.md](live/README.md)。
- commit 只放代码、文档、单测和 RESULT.md 引用的结果表。探索的中间产物——日志（`.log`）、剖析输出（`.txt`）、json 清单 / 进度、中间 parquet / pickle、PR 评论草稿——一律不入库（`.gitignore` 已挡住 `sellput/explore/` 下的这几类），要留的数字写进 issue 记录或 PR 正文（用户 2026-10-23）。`git add` 按文件点名，不用 `git add -A <目录>`。

## 三、探索方向

- **目标**：收益增大、回撤降低。收益增大、回撤也加深时，只要 Calmar 更高也鼓励；靠降低收益换来的 Calmar 提高不算进步（[笔记](../.agents/notes/implemented/process/2026-10-09-exploration-objective-calmar-gate.md)）。
- **做法**：从本质上找利润来源，看亏损的交易，放大赚钱的部分、截断亏钱的部分；自己深挖细节、找更好的策略，而不是对齐文书。只在真正需要用户拍板时才问。
- **当前要害**：开工前先读[探索复盘：先找要害](../.agents/notes/implemented/process/2026-10-12-exploration-path-hit-the-crux.md)（利润从哪来、亏在哪、哪些层已饱和、优先方向）。要害变了，收尾时同步那篇。

### 每轮四步（在 issue 记录里按顺序写，缺一步不开跑）

1. **拆利润**：用逐笔成交说明这轮要动的钱从哪来，拆到流、持有时段（开仓→当日收盘、隔夜 / 周末跳空、到期日盘中），IS 与 OOS 分开报。"某流全段净亏"这类前提必须先拆 IS / OOS 再用。
2. **拆亏损**：最大亏损单（至少 10 笔，不够就全部）逐笔写路径与卡点：亏在哪一段、仓位被比例 / 在场上限 / 尾部预算哪一道卡住、出场后抱着会怎样。
3. **对准机制出方案**：方案直接作用于第 1、2 步找到的某个机制，放大赚钱的那段，或截断亏钱的那段。
   - 开平仓门槛可以灵活：按流、按状态、按盘中路径条件触发都行，不限于固定倍数；门槛的形状由机制决定，不在结果上扫网格。
   - 写明这个机制在 IS 里有几次独立事件；少于 3 次的只报不判。
4. **要害检验**（判定时与五.1 硬规矩一起报）：
   - 领先集中度：`evaluate` 会列出两边各换回的 10 天（领先最多、落后最多），并判断换回后硬规矩是否仍成立（五.1 的一部分）。不成立时，写明领先最多的那几天是哪几次事件。
   - IS 单独是否成立。
   - 领先落在哪个机制上，与第 3 步的预期是否一致；不一致先查原因，不追加变体。

### 重开前先看

- **不要重做**：[RESULT.md 已否方向](RESULT.md#已否方向)里否掉的方向，除非有新数据或新机制，并在 issue 里写明为什么重开。
- **下面这些形式已反复试过，结果见[复盘笔记](../.agents/notes/implemented/process/2026-10-12-exploration-path-hit-the-crux.md)。**要重开，先在第 1、2 步拿出新的机制证据。例如"拆亏损发现周一收盘离短腿不到 0.5σ 的单，周二亏损率 40%，IS 里有 8 次独立事件"，据此做的出场门槛可以开；没有新发现、只换个倍数再试，不开。
  - 同一份尾部预算换主人：同日排序、跨日预留、删流挪额度、同一刻开仓拆到期日；
  - 固定倍数的出场：收盘停损的倍数 / 基准 / 形式、到期前夜平仓、到期日盘中停损；
  - 开仓时的权利金厚度 / IV 水平门槛。
- 一轮只打一个机制，变体不超过 4 个（主变体、套档、邻域、拆解），否掉就收。
- 当前在做的方向见进行中的 issue。

## 四、数据与口径 L

口径是"怎么比"，所有策略都按同一个口径报数，才能放在一张榜上比。怎么开仓、选哪些标的、用什么门槛、要不要提前平仓，都属于策略本身，可以自由探索，不写在这里。现行各档的具体做法见 [RESULT.md 现行做法](RESULT.md#现行做法)。

| 项 | 规定 |
|---|---|
| 数据 | 只用真实报价：期权用 ThetaData 盘口，标的和指数日线只用 yfinance（hive `yf_daily`）；有拆股的标的按 `download/yfdata.py` 的 `SPLITS` 还原成当时的真实成交价（与期权行权价一致）。数据覆盖会随下载增加，以 `data/` 里实际有的为准。一个策略要的数据在窗口起点还没有，就从有数据的那天起算，并在 RESULT.md 写明 |
| 窗口 | 以 `scripts/spec.py` 为唯一定义：IS 用来选参，OOS 是固定的样本外，全段 = IS 起点 → `DATA_END`。代码一律从它取，不手写日期。各段都从 $25k 重新起步 |
| 可执行 | 只用决策时刻已经知道的信息 |
| 成交 | 往实盘靠拢，由框架统一执行，策略只决定下什么单：市价单按下单时刻的真实报价对手价成交（卖按 bid、买按 ask）；限价单只有真实报价触及限价时才按限价成交，没触及就不成交。没有下单时刻的报价时，策略可以声明退回当天 EOD 盘口按同样规则成交，框架给这些成交打标记、在报告里列出占比；没声明就拒单 |
| 费用与到期 | 佣金 $0.65/张/腿/次；到期一律按标的到期日收盘价的内在价值现金交割（接近 IBKR、不做实物交割与行权后的股票，用户 2026-10-10）。到期前要不要买回短腿、避开实物交割，是策略的事 |
| 账户 | $25,000 起，整数张，不算闲置现金利息；在场最大亏损合计 ≤ 权益（`spec.MAX_INPLAY`），超了框架拒单；另报 $1M 一列，作参考 |
| 指标 | 年化、最大回撤（逐日净值）、Calmar、Sharpe（逐日净值，rf = 0、一年 252 天，没有持仓的日子记 0 收益）、最差一天、最差月；尾部情景报同跌 3% / 12% 的在场亏损 |

数据纪律：
- **只用真实报价。**不用合成或模型定价的期权数据；"长历史压力测试"（真实标的涨跌 + 样本中位数的行权价、宽度、权利金）也算合成，禁用。尾部只能分开报"到期损益公式"和"标的真实跌幅次数"，不合成净值。
- 回测更好的原因如果是数据缺失，就不算改进。先查数据覆盖。
- 下载规则：
  - 本机只开一个 ThetaData 下载进程，在后台跑；
  - `--max-dte` 设成研究实际要的最长到期，宁可一次下一个宽集合（call+put、最大 dte），小集合就能从本地派生；
  - 不为提速加 `--strike-range`（实测更慢）；`--workers` 默认已是槽数 × `OVERSUB`，不用再调；
  - 上传 HF bucket 一律按文件夹同步（`hf buckets sync <目录>`，整个 `data/extra` 或一个数据集目录），不逐文件 upload；先 `--dry-run` 看计划；上传由用户决定，agent 不自行上传（用户 2026-10-31）；
  - 下载器的设计见[下载器笔记](../.agents/notes/implemented/process/2026-09-29-thetadata-free-serial-pipeline.md)；提速与排查按 [PERFORMANCE.md](PERFORMANCE.md) 四。

## 五、怎么判

### 1. 唯一的硬规矩：算不算进步

新方案和对照（被改的那一档，或总览里尾部相近的现行档）在口径 L 上比，先满足下面任一条：
- **年化更高，回撤不更深**；
- **年化更高，回撤更深，但 Calmar 更高**。

同时还要过**换回 10 天**：把新方案逐日收益比对照领先最多的 10 天和落后最多的 10 天，都换成对照当天的收益，重新连乘后，上面那一条仍要成立。两项都过才算进步。这一项挡的是"只在几次压力日躲开了亏损"的领先；两边都换，是为了不把持仓路径分叉带来的正常起伏只扣不补（[复盘笔记](../.agents/notes/implemented/process/2026-10-12-exploration-path-hit-the-crux.md)）。

靠降低收益换来的 Calmar 提高不算进步。比较用全段 $25k 的年化、最大回撤、Calmar，数字由 `python -m scripts evaluate` 产出。
算进步的方案进榜，由用户决定要不要换默认档；不算进步的方案记在 issue 里，并在 RESULT.md 已否方向加一行。

### 2. 亮点：有就点名

下面这些都不是门槛，是加分项。满足哪几条，就在 issue 记录和 PR 正文里逐条点名；没满足的也照实写：
- OOS 也更好（年化更高，或回撤更浅）；
- $1M 本金下也成立；
- 同跌 12% / 同跌 3% 的在场亏损不更深；
- 有与样本无关的理由（成本、尾部机制、执行可行性、税务等）；
- 不靠单笔：去掉最好的一笔或最好的一周后仍然更好；
- 统计上站得住：IS 逐周收益差的配对置信度高，按试验次数打折（DSR）后仍高；
- 逐年稳定：多数年份不差于对照。

RESULT.md 的总览按全段 Calmar 排。评估方法与公式见[评估规范](../.agents/notes/implemented/process/2026-10-09-evaluation-spec-is-oos-fwd.md)（其中的 FWD 段已删，见[删除 FWD 段](../.agents/notes/implemented/process/2026-10-10-drop-fwd-segment.md)）。

### 3. 记录要求

- 每个试过的变体都登记进 `IB2/trials.csv`，零结果也登记，变体数用于 DSR 打折；`python -m scripts evaluate ... --register` 登记。已登记的变体只是换框架重跑，不重复登记。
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

框架（`engine/`）只管日期、数据、成交、到期、账户和产出格式，评估流水线在 `evaluate/`；用法见 [scripts/README.md](scripts/README.md)。
- **策略文件**：策略一律放在 `IB2/strategy/`，**一个策略只有一个 py 文件**：开什么、几点开、开多少、何时平都写在这个文件里，同一策略的不同档（如 VS15 / VS1）用文件里的 `VARIANTS` 表示，不另开文件。
  文件末尾给出 `STRATEGY`（插件类）与 `VARIANTS`，框架按文件自动发现，`python -m scripts run / evaluate <变体名>` 就能跑；变体名在所有文件间不能重复。
- **共用机制**：几个策略共用的工具与机制放 `scripts/plugin/`，不放进策略文件夹：`greeks.py`（定价、在链上算远期）、`weekday.py`（按星期几的 put 价差：流的目录、`Tier`、`WeekdaySpreads`）。
  同一机制再加一档只写参数（`Tier`）；机制本身要变，改 plugin 并说明对哪些档有影响。
- **数据需求**：策略在 `needs()` 里用 `Need(eod_max_dte, minutes, raw_dte, extra)` 声明要的链、分钟时刻、原始文件的 dte 与附加列（如 `volume`），在 `tickers()` 里声明另要的日线；回调里只经 `bt.view` 取数。
- **单测**：策略的单测放 `scripts/tests/test_<文件名>.py`，plugin 的放 `test_<模块名>.py`。新代码按 TDD：先写测试、跑红，再写实现、跑绿，每层完成就 commit。
- **改框架、plugin 或数据读取后，默认只核对代表档**（用户 2026-10-22）：`python -m scripts bitcheck --base <改前的引用> --only <代表档…>`，
  代表档挑能覆盖改动所涉插件与数据路径的几档（如 IWMWG60、VS15、SOXLF、QQQW），equity / trades / events 与改前逐表相同；有变化要能逐条说明原因，写进 PR 与 issue 记录。
  **全量 bitcheck（全部变体）不是默认步骤**：只有确有必要（代表档覆盖不到的共用逻辑，如成交、账户、到期）时，先向用户说明理由、经同意再跑。不另写核对脚本。
- 口径常量只从 `scripts/spec.py` 取。`sellput/explore/` 是旧链，只读参考。

### 2. 高负载代码（降复杂度、控内存、提速度）

读大数据、建缓存 / 面板、跑回测（含策略插件）的代码，写之前、改之前读 [PERFORMANCE.md](PERFORMANCE.md) 并照做：先 pyinstrument 剖析，改完逐位核对。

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
  RESULT2.md           IWMW 跨标的检验（#97）
  IWM.md               IWM 周末溢价（IWMWG60 等）：规则、利润与亏损来源，按决策链（开不开 → 几点开 → 选腿 → 开多少 → 成交 → 出场 → 容量）的全部检验与待办（#97、#115、#121）
  PERFORMANCE.md       高负载代码规范（剖析、惰性读、memo、策略插件怎么写才快）
  DOWNLOAD.md          ThetaData 下载清单的唯一正本：订阅期总目标、队列、实测、原始格式迁移（进度写在 #10 评论）
  trials.csv           试验登记表（DSR 打折用的变体数）
  scripts/             统一回测框架与评估流水线（engine/ plugin/ evaluate/ tests/，见 scripts/README.md）；
                       results.csv 是 RESULT.md 总览的来源；_cache/（分钟快照、回测结果）不入库
  strategy/            策略，一个策略一个 py 文件，框架自动发现：按星期几价差各系 iwmw.py（IWMW：IWM 周末溢价）vs15.py vsc15.py vc2.py v.py l.py i.py r.py e1.py
                       c80g.py b4g.py planc.py（只给参数，机制在 scripts/plugin/weekday.py）；soxl.py（SOXLF / SOXLCW1）
  download/            全部下载代码（脚本可直接运行，也被研究库导入）
    paths.py           数据根：IB2、DATA、EXTRA（hive 根，同步 bucket）、LOCAL（只留本机的 hive 根）、ENV（唯一定义处）
    hive.py            全部数据的布局与唯一读写入口：path / write 写，scan / read / files / dirs 读，audit 复查
    thetadl.py         ThetaData 期权原始下载；研究代码用 load_range()/load_cached() 内存投影   → option_*
    thetaref.py        ThetaData 参考资料（日历、到期日、利率）                                → ref/
    futudata.py        富途 OpenAPI 1 分钟 K 线（含盘前盘后、不复权；本机开 OpenD）             → ohlc_1m
    tdxclient.py       ThetaData 唯一的联网客户端：thetadatadx-py（Rust），期权数据原生格式原样返回；thetadl / thetaref 建 client 时用它
    ibdata.py          IB 历史 K 线                                                          → data/local 的 ib_<bar>
    yfdata.py          yfinance 日线（唯一的日线来源）；daily() 按 SPLITS 还原真实成交价         → yf_daily
    earn.py            按固定事件表（explore/earn/_events.parquet）下原始事件期权盘口（经 thetadl events）→ option_events
  data/extra/          只放从数据源下载的原始数据，全部按 hive 分区（见下；不入库，同步到 HF bucket 的 extra/）
  data/local/          只留本机的原始数据（ib_<bar>），同样的 hive 布局，不同步 bucket
  live/                IB 实盘下单（README.md 给人：运行、报错、发布；AGENTS.md 给改代码的 agent：分层、验证）；runs/ 不入库
  temp/                本地临时 worktree 与草稿（不入库，见二.5）
  test/                download/ 的离线单测、
                       接口试用 notebook 及其样例数据（futu.parquet、ib.parquet）
  sellput/             sell put / put spread 研究：库（margin.py、options.py、spread.py）、notebook、单测、
                       README.md（代码在哪、怎么跑、怎么复现榜单；结果写 RESULT.md）
    explore/           全部探索（不约束内部）：spread/ soxl_timing/ weekend/ opt/ ab_xasset/ xasset_w/ intraday/
                       theta_value/（Value 批量下载）futu1m/ earn/（财报事件表）
```

常用下载命令（在 `IB2/` 目录运行，`--plan` 只列计划不联网）：

```
python download/thetadl.py option-eod SPXW:120 IWM:120 --tier value   # 期权 EOD，每个标的单独 max_dte → hive option_eod
python download/yfdata.py SOXL ^VIX                                  # yfinance 日线 → hive yf_daily（整段重拉覆盖）
python download/earn.py                                               # 固定事件表 → 财报事件期权盘口
python download/futudata.py ohlc-1m [SYM ...] --through 2026-09      # 富途 1 分钟 K 线（本机开 OpenD；额度 100 只 / 7 天）
# Value 订阅（--tier value 或 THETADATA_TIER=value；2020 起、2 并发），盘中端点必须给 max_dte：
python download/thetadl.py option-quote SPY:10 --tier value --newest-first       # 全天 1 分钟 NBBO → hive option_quote_1m
python download/thetadl.py option-oi SPY:120 --tier value                        # → hive option_oi
python download/hive.py audit                                                    # 复查：同一分区不能混入两种规格、区间不能重叠
python download/hive.py compact                                                  # 把 option_eod / option_oi / ohlc_1m 的月文件并成年文件（下载器写完会自己并）
uvx hf buckets sync data/extra hf://buckets/silverwolf-x/i/extra --exclude .thetadl.lock   # 整个目录一条命令同步（只增不删、已传的自动跳过），传后逐路径核对
```
thetadl 全部端点**只下整月**（events 一事件一块），直接写进 hive 分区；未走完的当月、被 `--end` 截断的月不下，
分区里只有整月文件。`option_eod`、`option_oi`、`ohlc_1m`（`hive.COMPACT`）一个标的一年只留一个区间文件 `<规格>_YYYYMM-YYYYMM`：
下载器照旧按月下载、写月文件，写完由 `hive.compact` 把同规格的连续月份原样拼进该年的区间文件、逐月核对后删月文件，当年每月重写一次
（小文件太多，用户 2026-10-31；见[小数据集按年存](../.agents/notes/implemented/architecture/2026-10-31-hive-year-files-for-small-datasets.md)）。分区里已有能推出整块的超集（如有 dte120 时要 dte50）就不下载，
分区只放一个超集规格（更小的 dte 由 `load_range` 在内存过滤）。`--cache` 只用来把根指到临时目录（单测）。

### data/extra：全部数据一个 hive 布局

`<数据集>/underlying=<SYM>/[year=YYYY/[month=MM/]]<原文件名>`，分区深度按数据集固定（`hive.LAYOUT`）。读写一律经 `download/hive.py`：

```python
import hive
hive.scan('option_quote_1m', 'IWM', a, b)   # LazyFrame：先按目录名剪出与 [a, b] 相交的分区，再 hive 载入；underlying / year / month 成列
hive.read('yf_daily', 'SPY')                # 整表（不带分区键列）
hive.scan('ohlc_1m')                        # 整个数据集 glob（核对、探索；每次要列全部文件，约 0.2 s）
hive.path('option_quote_1m', 'QQQ', 'QQQ_quote_1m_0930-1600_dte10_202401.parquet', 2024, 1)   # 唯一拼路径处；hive.write 原子写 zstd 19
```

| 数据集 | 分区 | 文件 | 写入者 |
|---|---|---|---|
| `option_eod` | 标的 / 年 | `<SYM>_eod_dte<N>_<YYYYMM-YYYYMM>`（66 档 dte120，2020-01 起，call+put；一年一个区间文件）；put-eod 写 `_put_eod_dte<N>`，已有超集时不写 | `thetadl.py option-eod` / `put-eod` |
| `option_oi` | 标的 / 年 | `<SYM>_oi_dte<N>_<YYYYMM-YYYYMM>`（06:30 ET 发布，反映前一交易日；66 档 dte120；一年一个区间文件） | `thetadl.py option-oi` |
| `option_quote_1m`、`option_quote_<iv>` | 标的 / 年 / 月 | `<SYM>_quote_<iv>_<HHMM>-<HHMM>_dte<N>_<YYYYMM>`（1m：指数 5 档 0930-1615 dte45，其余 0930-1600 dte10），逐日请求、按月成文件 | `thetadl.py option-quote` |
| `option_at` | 标的 / 年 / 月 | `<SYM>_at<HHMM>_dte<N>_<YYYYMM>`：某一美东时点的最后 NBBO | `thetadl.py option-at-time` |
| `option_trade_quote` | 标的 / 年 / 月 | `<SYM>_tq_<HHMM>-<HHMM>_dte<N>_<YYYYMM>`：逐笔成交 + 成交时的 NBBO | `thetadl.py option-trade-quote` |
| `option_greeks1_<iv>` | 标的 / 年 / 月 | `<SYM>_greeks1_<iv>_<HHMM>-<HHMM>_dte<N>_<YYYYMM>`：Greeks 一阶 + IV + 标的价 | `thetadl.py option-greeks1` |
| `option_quoteb_<iv>` | 标的 / 年 / 月 | `<SYM>_quoteb_<iv>_<HHMM>-<HHMM>[_b<band>][_n<nexp>]_dte<N>_<YYYYMM>`：1 秒 / tick 报价，逐行权价请求（现价带 ±band%、最近 nexp 个到期；不带就是全链） | `thetadl.py option-quote-band` |
| `option_events` | 标的 / 年 | `<SYM>_<YYYYMMDD>`（入场日）：财报事件期权 EOD；事件表在 `sellput/explore/earn/_events.parquet` | `earn.py`（经 `thetadl.py events`） |
| `ohlc_1m` | 标的 / 年 | `<SYM>_ohlc_1m_ext_<YYYYMM-YYYYMM>`：富途 1 分钟 K 线原样 13 列（60 档，2020-01 起；一年一个区间文件） | `futudata.py ohlc-1m` |
| `yf_daily` | 标的 | `<T>.parquet`（`^` 换成 `_`）：OHLC（按拆股调整过）+ adj（复权收盘）+ volume，全历史。全部日线（框架的日历、交割、信号，`margin.load_daily`）只读它，经 `yfdata.daily` 按 `SPLITS` 还原真实成交价。yf 只留这一个数据集（用户 2026-10-23）：日内线用 `ohlc_1m` | `yfdata.yf_daily` |
| `ib_<bar>`（在 `data/local/`，不同步 bucket） | 标的 | `<SYM>_<bar>_[WHAT_][ETH_]<start>_<end>.parquet` | `ibdata.py` |
| `ref/` | 平铺 | `calendar/`、`expirations/`、`rate/` | `thetaref.py` |

`.nodata` 是"该块确认无数据"标记；`.gaps.json` 列出盘中块里因服务端数据损坏而跳过的（日期、到期日、单边、行权价），其余数据完整；两者都在数据所在的分区目录。
ThetaData 下载层必须原样保存 SDK 返回的全部列、类型、值、空值和行序，不得删列、改名、转换、排序、去重或写派生子集。
期权原始文件只有 thetadatadx 原生格式（`date` + `ms_of_day` / `created_ms_of_day`、整数 `expiration`、`C` / `P`；2026-12-01 起旧的官方 SDK 格式不再认，
见 [DOWNLOAD.md](DOWNLOAD.md) 二）。"没有价格"原样是 0（报价两侧同时为 0），**有效报价 = ask > 0**。读原始数据只经 `load_range` / `load_cached`。
落盘一律 Parquet zstd level 19（`hive.PARQUET`）。期权四类、`ohlc_1m`、`yf_daily`、`ref/` 与 HF bucket `silverwolf-x/i` 的 `extra/` 逐路径一致（`yf_daily` 用户 2026-10-23 决定上传）。
`data/local/` 用同样的 hive 布局放只留本机的数据（`ib_<bar>`），读写时给 `root=LOCAL`。
`load_range()` / `load_cached()` 仅在内存将整数 date / expiration 转为日期、ms_of_day 转为 minute，选择 DTE/right/区间/时间窗及研究列（strike、bid、ask 是原始列，按它们过滤能下推到读文件）。
原始超集可被读取复用，但不生成 put/dte 子集文件。`load_range(raw=True)` 返回所选原始行的完整供应商列；
`download=False` 严格离线且缺覆盖时报错；`load_cached` 只读已有覆盖，适用于允许历史缺口的探索。

### 规则

1. **`data/` 只放数据源下载的原始数据。** 加工结果、pickle 缓存、回测输出、手工整理的表都不进 `data/`，放在产生它的探索目录内部。
   新数据源在 `data/extra` 下新开 hive 数据集（加进 `hive.LAYOUT`），不在 `data/` 下另开平铺目录。
2. **下载数据的代码只放在 `IB2/download/`**，docstring 写明输出到 `data/` 的哪个位置。
   研究库可以有"缺了就下载"的函数（如 `sellput/options.py`），但必须调用 `download/` 里的函数（如 `thetadl.load_range`），
   不在研究库里自己发请求、自己写缓存。`sellput/explore/opt/data.py`、`sellput/explore/_yf.py` 只转引 `download/`。
3. **数据读写只经 `download/hive.py`**（用户 2026-10-23）：拼路径只用 `hive.path`，读只用 `hive.scan` / `read` / `files`
   （thetadl、market 按文件名挑文件、算指纹时用 `hive.dirs`），不在别处手写 `data/...` 路径或 glob。数据根只在 `download/paths.py` 定义
   （`IB2`、`DATA`、`EXTRA`、`LOCAL`、`ENV`），其它模块先 `sys.path.insert(0, <IB2>/"download")` 再 `import hive`、`from paths import EXTRA`。
4. **每次探索结束就清理外层残留。** `IB2/` 根、`download/`、`data/`、`test/`、`sellput/`（除 `explore/`）里不留备份目录（`.bak`）、
   下载日志、排队脚本、一次性整理脚本、`__pycache__`。临时文件只能放在 `sellput/explore/` 内部或 `IB2/temp/`。
5. **ThetaData 同一账户的在途请求数受订阅档限制（FREE 1、VALUE 2、STANDARD 4、PRO 8），本机只开一个下载进程。**
   同一账户只能有一个会话：下载期间不开官方 thetadata SDK、thetadatadx-mcp-server 或别的客户端（新登录会踢掉下载进程）。档位用 `--tier` 或环境变量
   `THETADATA_TIER` 声明（默认 free），决定历史起点和请求槽数。移动或改写 `data/extra/` 前，先确认没有下载进程在跑
   （`data/extra/.thetadl.lock` 是操作系统文件锁，文件常驻、不会删除，文件存在不代表有进程在跑；
   要看有没有 thetadl / python 下载进程。请求槽是进程内信号量，不再有跨进程槽锁文件）。
6. **`data/`、`temp/` 不入库，删了不可恢复。** 批量删除或移动前先向用户确认。
7. **整理数据不默认全量核对**（用户 2026-10-22，#113）。按操作定核对多少：
   - 只搬移、复制、硬链接、改名（内容不变）：只核对文件身份（同一文件 / 大小 / 文件数），不逐值读数据；
   - 删除被超集覆盖的子集、改写文件内容：先抽样核对（每类数据各取最大的几个文件，加上边界月份），抽样全过就照做；
     抽样有不一致才扩大到那一类，并把不一致交用户判断；
   - 只有用户明确要求，才逐个文件全量核对。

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

### Running code here
- Run Python from `IB2/` as `uv run python …` (deps live in the root `.venv`, listed in the untracked root `requirements.txt`).
- Scratch scripts go in `IB2/temp/`: Git Bash's `/tmp` is a different directory from the one Windows Python sees.
- Commits pass through `.pre-commit-config.yaml` (ruff + `IB2/live` tests + `.env` guard). When a hook fails, fix the cause and commit again.
- Pick the branch name before opening its PR: renaming the remote branch closes an open PR for good.

### When unsure
- Ambiguous requirement or destructive action (delete files, overwrite results,
  force push, drop data) → **AskUserQuestion** before acting. Do not guess.
- Never claim a task is done without verifying it (run it, test it, or check the output).
