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
- **保护**：盘余 < 10 GB 时 SIGSTOP 下载子进程，上传释放到 > 20 GB 再 SIGCONT；到时间预算（默认 320 分钟）
  SIGTERM 下载、做最后一次同步核对释放；没写成月文件的日分片在 `.parts`，不上传，下一轮重下那个月。
- **接力与单会话**：workflow `concurrency: thetadata-session`（不取消在跑的），一轮结束 `gh workflow run` 派下一轮，
  cron 每 30 分钟兜底；全部批次完成时 cloud.py 写 `ALL_DONE`，workflow 把自己 disable。下载机不再下载，
  只把 B0-2..B0-5 本地已下的同步上去（同一账户只能一个 ThetaData 会话）。

## Alternatives considered

- **继续用下载机，换更快的代理节点**：不用改代码。否掉：节点会被人或订阅切换，夜里已经断过；上传受代理上限，
  4 核 runner 上下载也不慢于下载机。
- **instabox 免费机**：4 核、出口直连、实测同样 394 s。否掉：出站每月 100 GiB、上传限 ~6 MB/s、单次最多 120–480 分钟，
  装不下这批几百 GB 的上传；Pro 档要付费。
- **每轮把 state.json 存进 bucket 或 artifact 当进度**：实现简单。否掉：bucket 本身就是要核对的东西，另存一份状态会和
  远端实际文件不一致；按远端文件判定完成，中途被杀也不会错。
- **workflow 文件放在工作分支、靠 push 触发**：不碰 main。否掉：`schedule` 与 `workflow_dispatch` 只认默认分支上的文件，
  没法自动接力；main 上只多一个调度文件。

## Consequences

- 收益：上传不再是瓶颈，下载不经代理；runner 坏了、超时了、被取消了，下一轮按远端文件续上；进度在 issue 里实时可见。
- 代价：每轮开头要解析全部批次并按数据集列一次远端（几分钟）；被打断的那个月要重下；EOD / OI 批次多一次拉回。
  仓库公开，Actions 日志公开（日志里没有密钥，key 只写进 runner 上的 `IB2/.env`）。
- 下载机的 `run.py` / `queue.sh` / monitor 看门狗不能再启动下载，否则和 Actions 抢同一账户的会话。
- 测试：`IB2/test/test_theta_cloud.py`（--skip-remote、核对后只删盘中 parquet、EOD/OI 拉回失败跳批、进度渲染）。
