# Agent Note: issue #10 的 B1–B4 下载搬到 GitHub Actions：bucket 当进度正本，边下边传边删，按轮接力

Status: implemented

## Problem

下载机（DESKTOP-4KEIUAR）只能经代理连 ThetaData 与 HF：上传常年 3–4 MB/s、节点一抖就断，2026-11-30 夜里换节点后
上传掉到 0.1 MB/s，B0-2 同步两次失败。仓库 2026-12-01 改为公开后，Actions 的标准 runner 是 4 核 / 16 GB / 约 87 GB 空盘，
分钟数不计费；实测（[写盘解耦](../architecture/2026-12-01-thetadl-write-decoupled-sdk-slots.md) 之后）同一批 24 块 394 s，
3 GB 上传 8 s。但 runner 每轮是新机器、单个 job 最多 6 小时，run.py 的 state.json 与「整批下完再同步」都用不上。

## Decision

- **入口**：`IB2/sellput/explore/theta_standard/cloud.py`（复用 run.py 的 plan / hf / sync / is_intraday / select），
  workflow 在默认分支 `main` 的 `.github/workflows/theta-queue.yml`，只负责调度；代码从 `i10/r1-thetadatadx` 检出。
- **进度正本是 bucket**：块的月文件或 `.nodata` 在 `hf://buckets/silverwolf-x/i/extra` 里就算完成。
  thetadl 新增 `--skip-remote FILE`（每行一个相对数据根的路径），把这些块从 `jobs` 里剔掉（不只是 `todo`，
  因为 `Downloader.run` 还会按本地 `done()` 再算一遍）。
- **EOD / OI 先拉回**：`hive.COMPACT` 的数据集每年一个区间文件、当年每月重写。开跑前把远端已有的这些
  `<数据集>/underlying=<SYM>` 目录 `hf buckets sync` 回本地；拉不回来就跳过本批——本地缺年文件时新几个月会并出
  只含新月份的年文件，同步会覆盖远端完整的那份。
- **三条线程互不等待**：下载线程逐批起 thetadl 子进程；上传线程每 60 s 按文件夹同步（与 run.py 同命令、同排除）、
  列远端逐个核对大小，一致的盘中 parquet 立即删本地（EOD / OI、`.nodata`、`.gaps.json` 留着）；监控线程每 60 s
  打一行 tqdm 风格进度，并原地改 issue #10 上带 `<!-- theta-cloud-status -->` 的那条评论（外部观察窗口）。
  批次完成、测速结果追加到带 `<!-- theta-cloud-log -->` 的那条记录评论（`log_append`，超过 6 万字符从最早的截掉）；
  本轮没起 thetadl 的批（远端早已齐全）不记。最初每件事各发一条新评论，加上 B0-4 每轮误报「完成」，一天刷了 29 条，2026-12-01 合并后删掉。
- **保护**：盘余 < 10 GB 时 SIGSTOP 下载子进程，上传释放到 > 20 GB 再 SIGCONT；到时间预算（默认 320 分钟）
  SIGTERM 下载、做最后一次同步核对释放。
- **跨轮续传没写完的月份**：日分片在 `<月文件>.parts/<任务哈希>/`，不进正式同步（`EXCLUDE`）。收尾时 cloud.py
  `stash_parts` 把还在的 `.parts` 挪进暂存目录，`hf buckets sync … _parts --delete` 镜像到 bucket 根下的 `_parts/`
  （远端只留当前没写完的）；开跑时 `restore_parts` 拉回原位，月文件或 `.nodata` 远端已有的跳过；thetadl 见到已有的
  日分片就跳过那天。开跑时没拉回成功则收尾不带 `--delete`。
  中途也存：上传线程每 `PARTS_EVERY`（180 s）`checkpoint_parts` 把所有已写成的日分片硬链接进暂存目录、增量推到
  `_parts`（不带 `--delete`、不挪原文件、不占盘）。取消、runner 挂掉都不走收尾，最多丢最近 180 s 加在途的那几天。
  只在收尾存是第一版的缺陷：2026-12-01 两次取消 run 丢了 6.6 GB + 1.9 GB 日分片。
- **盘中月文件先存 zstd 3，另由并行作业重压成 zstd 19**：4 核 runner 上 trade-quote 的 zstd 19 把 CPU 吃满（实测 99–100%，
  待压缩积压 8→11 块，下载从 29.5 掉到 8–13 MB/s）；同一文件 zstd 19 比 3 慢约 24 倍、只小约 13%（下载机实测）。
  `thetadl --zstd-level 3` 只作用于盘中月文件，EOD / OI 始终 19（会反复并成年文件，重压会和覆盖竞争）。核对上传后把
  「路径 	 远端 xet_hash」登记到 bucket 的 `_meta/zstd3/`（只增）；登记成功才删本地。`recompress.py`（main 上
  `.github/workflows/theta-recompress.yml`，每小时 cron，另由 theta-queue 每轮收尾顺带派一次，matrix 4 片）重压「远端哈希仍等于登记值」的文件：读回逐值比较、
  上传前再确认哈希没变才覆盖；覆盖后哈希变了自然出列。它不占 ThetaData 会话。
  登记分两阶段：`upload_pass` 同步前先登记意向（`路径 TAB`，哈希留空，文件名带 `-intent`），核对后再登记哈希；意向没登记上
  就整轮不同步（`R.sync` 同步整个数据根，没法只排除某几个文件）。取消正好卡在「已上传、未登记哈希」之间时，`recompress.adopt`
  见到只有意向、远端已有的文件，补登记远端当前哈希再照常重压。只登一次哈希的第一版有这个窗口：文件以 zstd 3 留在 bucket，
  下一轮按远端已有跳过、重压只认登记，就永远停在 zstd 3（2026-12-01 多次取消后逐个核对过，当时没有漏登记的）。
  重压是流式的（`recompress.rewrite`：`scan_parquet → sink_parquet` zstd 19，按源文件行组分段读回精确比较）。最初整表读入、
  写出、整表读回比较，内存随文件线性涨（本机 1000 万行 1.9 GB、3000 万行 5.3 GB），SPXW Greeks 五千万行的月文件两个进程
  就撑爆 16 GB runner（2026-12-01 run 46612714351 分片 0、3「runner 收到关机信号」）；流式 3000 万行峰值 1.0 GB、耗时相同。
  pyarrow 逐行组写内存更省（0.23 GB）但单线程压缩慢 11 倍，没用。
- **接力与单会话**：workflow `concurrency: thetadata-session`（不取消在跑的），每轮**开头**就 `gh workflow run` 派下一轮，
  排在组里等本轮结束。原先在收尾步骤里派：2026-12-02 run 46689643733 跑到 5h10m 时「hosted runner lost communication」
  （状态评论 45 分钟前就停了更新，当时在途 6 个 NDXP 五千万行级的块，疑似内存饿死，之后状态行加了可用内存），
  收尾步骤没跑、链断了；cron `17,47` 理论上兜底，实际 12-01 全天一次 schedule 都没触发，队列空停近 9 小时。
  排队那条在 runner 怎么死都会接上；那条删不掉的幽灵 run 46580995502 不挡排队（实测）。代价：`gh run cancel` 只停当前轮，
  要停整条队列用 `gh workflow disable`。另有两个看门狗和进程内内存 / 卡住保护，见 [全自动续跑](2026-12-02-theta-queue-watchdog-memory-guard.md)。全部批次完成时 cloud.py 写 `ALL_DONE`，workflow 把自己 disable。下载机不再下载、也不再上传
  （同一账户只能一个 ThetaData 会话；2026-12-01 05:10 它经代理连不上 HF、同步卡死近 2 小时，B0-2..B0-5 改由云端重下补齐，
  远端已有的块自动跳过；2026-12-01 逐文件核对远端齐全后，下载机上的仓库、数据、脚本与 gh 登录已全部清掉）。
  **2026-12-01 晚起下载和上传又搬回下载机（`cloud.py --local`，theta-queue 停用；下载机直接压 zstd 19），Actions 的重压只消化存量 zstd 3**，见
  [下载搬回下载机](2026-12-01-theta-local-download-actions-recompress.md)；本篇其余机制（bucket 当正本、zstd 3 登记、重压）照旧成立。同晚测速后又回到 Actions、1 秒批次暂停，见
  [1 秒暂停与回到 Actions](2026-12-01-theta-1s-paused-back-to-actions.md)。

## 实测：Greeks 慢在服务端，2016 年部分标的没有 Greeks

- 2026-12-01 停队列在 Actions 上对照（SPXW 2018-05-14..16 三天）：报价每天一个 `*` 请求 728 万行 14.4 s（507k 行/s）；
  Greeks 现行切法（按天、按到期日逐个，`fetch_option_greeks1`）同样 728 万行 92.3 s（79k 行/s）；Greeks 每天一个
  `expiration=*`（带上 45 天外的到期日）1160 万行 82.8 s。QQQ 同三天：全并发按天×到期日 136k、按到期日跨 3 天 120k、
  `*` 162k（多下 2.6 倍行）。不论怎么切，服务端出 Greeks 都只有报价的 1/4–1/6；线上 SPXW Greeks 每块 5000 万行
  2100–2400 s、4 块并行约 9 万行/s，与此一致。切法不改。
- ThetaData 没有 SPY、IWM、SPXW 2016 年的 1 分钟 Greeks（2016-06-15、2016-12-14 的 `*` 与单个到期日请求都回 NotFound，
  同日报价正常，2017-01-18 起有）；QQQ 2016 有。远端这 36 个月是 `.nodata`，属实，不重下。

## 诊断：SDK 计量与各数据集的实测速度

- 旧统计口径太粗：thetadl 的「请求」按天计，1 秒报价带一天是约 150 次逐行权价 SDK 调用；「SDK 请求累计」含在
  thetadatadx 里排队等槽的时间（8 个执行者抢 4 个槽，满载时约等于 2 × 墙钟），看不出槽占没占满、每次多慢。
- `tdxclient.Meter` 在 `_Guarded` 里计每次 SDK 调用（在途数对时间积分、调用数、失败数），在 `Client._out` 里计行数，
  只计数、不改行为。thetadl `Downloader.run` 每 `DIAG_EVERY`（300 s）打一行 `诊断 5m：SDK 调用 N 次 · 槽占用 x% ·
  每次 t s · 每次 k 千行 · r 千行/s · 在途均值 m`，收尾打一行 `全程诊断`；cloud.py 把最近一行放进状态评论的「SDK：」。
  读法：槽占用 ≈ 100% 而行/秒低 → 服务端出数慢，加执行者、换切法都没用；槽占用低 → 本地没把槽喂满。
- 状态评论的「待压缩」改名「在下 N 块（日分片）」：它数的是 `.parts` 目录，同时在下的块都算，不是压缩积压；
  「最近同步」改名「最近上传」：只在有新写成的文件时刷新，单块一小时以上的批次里几十分钟不动是正常的。
- Actions 实测（run 46488809027、46543194987 的收尾行；行/秒 = 行数 ÷ 墙钟）：

  | 批 | 数据集 | 行/秒 | 「SDK 请求累计 ÷ (4 × 墙钟)」 |
  |---|---|---|---|
  | B0-2 | SPXW 1 分钟报价 | 104 万 | 1.97 |
  | B0-5 | QQQ、SPY 1 分钟报价 | 88 万 | 1.97 |
  | B1-1 / B1-2 | trade_quote dte10 | 63 万 / 45 万 | 1.95 / 1.96 |
  | B1-3 / B1-4 | Greeks 一阶 | 11 万 / 13 万 | 1.99 / 1.98 |

  四类都是槽一直满（比值 ≈ 2 = 8 个执行者都在 SDK 里），慢的批是服务端出数慢。1 秒报价带（B2、B4）的上限见
  11-30 下载机测速（`IB2/temp/ib3dl/probe_speed3.log`）：逐合约 call+put 一请求每次约 1.57 s、约 11–12 万行/秒；
  行权价通配 + strike_range 10 分钟窗口要 94 s；tick 逐合约每次 3.9 s，按合约算更慢。
- 1 秒报价带在 Actions 上的切法对照用 `IB2/download/probe_band.py`（一个交易日、每种切法限 50 s、逐请求打明细，
  共约 4 分钟）：逐行权价 4 并发 / 1 并发（看 4 个槽是不是真并行）、逐行权价 1 分钟（每次请求的固定开销）、
  单到期日行权价通配。它占会话，所以不单独起 workflow（cron 每 30 分钟新排一个 run，会把排队中的测速挤掉），
  而是放进 cloud.py：检出的代码里有 `theta_standard/PROBE_ONCE` 时，本轮开跑前先测（硬限 360 s），汇总行发到
  issue #10；测完提交删掉 `PROBE_ONCE`。第一轮（17:13）：逐行权价 1s 4 并发 p50 1.48 s、12.5 万行/秒，1 并发
  1.49 s（4 个槽真并行），1m 0.08 s，单到期通配 > 50 s。第二轮（17:37，每组 8 个请求 4 并发，每次 p50）：
  旧日期冷 2.05 s、立刻重跑热 1.58 s（缓存只快约 20%）、近期日期冷 1.93 s；1s 只取 1 小时 1.39 s（数据 1/6.75，
  耗时只少 32%）；tick 全天 4.47 s（p90 9.3 s，每合约 0.5–2.8 百万行）；同一行权价连续 8 天墙钟 7.1 s，对照同日 8 个
  行权价 4.2 s。结论：1 秒请求的成本主要是服务端按「合约·日」的固定开销（像是每次扫当天 tick），切时间窗、改用 tick
  本地重采样、按合约排序都省不下来；剩下的手段只有加槽（Pro）或少请求「合约·日」（收窄 band / nexp）。
- 生产诊断（run 46613946460，B2-1 从新到旧，前几个月上一轮刚请求过）：每次 0.50 → 0.84 → 1.01 s，
  38 → 23 → 19 万行/秒，槽占用一直 100%。
- 盘中逐日任务按块序号领取（thetadl `DayPool`）：原来的先进先出线程池在生产里让几个月交错推进——2026-12-01 B2-1
  连续三轮开跑 25–50 分钟都是「在下 6–8 块、完成 0 块」，月文件写不出来，上传和进度都不动。本机替身剖析（先进先出对
  按块序号优先，完成曲线相同）没复现，一度据此没采用；以生产为准改用 DayPool。总吞吐不变，月文件均匀产出。
- 每小时整点前后服务端断一次 h2（`tdxclient: 传输层断线`），换客户端、几次 ResourceExhausted 重试后照常，速度不掉。
  B1-3 里一段 10 分钟下行为 0 是 SPY 2016 Greeks 无数据，每个空月仍要 400–700 s 才回 `rows=0`。

## Alternatives considered

- **继续用下载机，换更快的代理节点**：不用改代码。否掉：节点会被人或订阅切换，夜里已经断过；上传受代理上限，
  4 核 runner 上下载也不慢于下载机。
- **instabox 免费机**：4 核、出口直连、实测同样 394 s。否掉：出站每月 100 GiB、上传限 ~6 MB/s、单次最多 120–480 分钟，
  装不下这批几百 GB 的上传；Pro 档要付费。
- **每轮把 state.json 存进 bucket 或 artifact 当进度**：实现简单。否掉：bucket 本身就是要核对的东西，另存一份状态会和
  远端实际文件不一致；按远端文件判定完成，中途被杀也不会错。
- **保持 zstd 19、接受 CPU 限速**：格式不变、不用重压。否掉（用户 2026-12-01 定）：主要瓶颈就是它，下载被拖到网络上限的三分之一。
- **永久改成 zstd 3**：最简单。否掉：bucket 约大 13–15%；重压能并行、不占下载会话，代价只是多一次下载上传。
- **重压作业直接读每个文件的 parquet 文件尾判断压缩级别，不靠登记**：不用动上传顺序，漏登记的也能找出来。否掉：parquet
  文件尾只记压缩算法（ZSTD），不记级别，zstd 3 和 19 看不出区别；按压缩比猜不可靠，还要读遍 bucket 里几千个文件。
- **workflow 文件放在工作分支、靠 push 触发**：不碰 main。否掉：`schedule` 与 `workflow_dispatch` 只认默认分支上的文件，
  没法自动接力；main 上只多一个调度文件。
- **诊断时在 tdxclient 再套一层槽数大小的信号量，分开量排队与服务时间**：数字最直接。否掉：
  [写盘解耦](../architecture/2026-12-01-thetadl-write-decoupled-sdk-slots.md) 刚删掉同样的一层（双层限流、日志里的
  「等待」误导人）；按 min(在途, 槽数) 对时间积分已经能算出槽占用和每次服务耗时，不必改请求路径。

## Consequences

- 收益：上传不再是瓶颈，下载不经代理；runner 坏了、超时了、被取消了，下一轮按远端文件续上；进度在 issue 里实时可见。
- 代价：每轮开头要解析全部批次并按数据集列一次远端（几分钟）；被取消的 run 里没写完的月份要重下；每轮收尾多推一次 `_parts`（1 秒报价带最多几 GB）；EOD / OI 批次多一次拉回。
  仓库公开，Actions 日志公开（日志里没有密钥，key 只写进 runner 上的 `IB2/.env`）。
- 下载机的 `run.py` / `queue.sh` / monitor 看门狗不能再启动下载，否则和 Actions 抢同一账户的会话。
- 测试：`IB2/test/test_theta_cloud.py`（--skip-remote、核对后只删盘中 parquet、登记失败不删、EOD/OI 拉回失败跳批、进度渲染、
  --zstd-level 只管盘中月文件、重压逐值一致且哈希变了出列、远端哈希不符不覆盖、状态评论带 SDK 诊断）；
  `test_theta_cloud.py` 另有 `_parts` 拉回跳过远端已完成的月、推送只在开跑拉回成功时带 `--delete`、中途推送不动原文件不推 .tmp；
  `test_tdxclient.py`（计量：失败也退出在途、busy 封顶于槽数、诊断行格式）、`test_thetadl_intraday.py`
  （`test_run_logs_meter_diagnosis`：定时诊断与全程诊断、调用数对得上）。
