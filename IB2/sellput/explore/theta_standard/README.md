# theta_standard：Standard 订阅月下载机队列（#10，B 线）

临时脚本，下载机用。`manifest.py` 是 B0–B15 下载命令的正本（159 批，B11 名单排好、B13 下过后 190 批；一批 = 一次 `thetadl.main`，占位批 B11-0 起 `pool.py`、B13 起 `refdata.py`、B15 起 `dec.py`；各档内容与优先级见 [DOWNLOAD.md](../../../DOWNLOAD.md) 二）；`run.py` 按顺序逐批下载，可选每批下完同步 HF bucket、核对远端大小、释放本地盘中文件。B5（旧数据转原生格式，不联网）用 `download/convert.py`，命令见 DOWNLOAD.md 二「下载机命令」。

## 下载机准备（一次）

1. 拉分支：`git clone` 本仓库后 `git checkout i10/r1-thetadatadx`（合进 main 后改拉 main），`git pull`。
2. `IB2/.env` 写 `THETADATA_API_KEY=...`（不入库）。
3. 依赖：`pip install thetadatadx-py polars`（或在仓库根 `uv sync` 后用 `uv run python`）；`uvx` 可用（同步用 `uvx hf`）。
4. HF：`uvx hf auth login`，或在环境变量里放 `HF_TOKEN`（要 `silverwolf-x/i` 的写权限）。
5. 给 `thetadata.us`、`thetadata.net` 配直连（代理规则里走 DIRECT），下载流量不过代理。
6. 下载期间这个账户不在别处登录 ThetaData（本机的探针、`thetaref`、联网测试都要等它停）。

## 跑

在 `IB2/` 下（Git Bash）：

```
python -B sellput/explore/theta_standard/run.py --plan                       # 不联网：每批状态与块数、估算
L=sellput/explore/theta_standard/run.log
nohup sh -c "python -B sellput/explore/theta_standard/run.py --sync --report > $L 2>&1; echo EXIT_CODE=\$? >> $L" &
```

- 只跑某几档 / 某几批：`--tier B0 B1`、`--only B0-5 B1-1`。
- 磁盘不够时加 `--free`（须同 `--sync`）：远端核对一致后删本批的盘中文件，EOD / OI 留着。
- 想先看同步会传什么：`--dry-run-sync`（只打印 `hf buckets sync --dry-run` 的计划）。

## 看进度

- `progress.log`：每批下载结束、每次同步核对结束各一行（时间、批名、返回码、文件数与字节、用时）；`--report` 时同一行也评论到 issue #10。
- `run.log`：thetadl 的逐块输出；`grep -E "FAIL|RETRY|失败|EXIT_CODE" run.log`。
- `state.json`：每批状态（已下 / 已同步 / 已释放 / 失败 / 同步失败）；`--plan` 会把它和 thetadl 的块数一起列出来。

## 续传

中断或有失败批后，重跑同一条命令：已同步（及 `--free` 下已释放）的批直接跳过；已下未同步的只补同步；失败批交给 thetadl，它自己跳过已下的块与日分片。要强制重做某批，从 `state.json` 删掉那一项再跑。


## 下载机常驻队列（2026-12-01 晚短暂使用，已停用；现行是下面的云端队列）

下载机 DESKTOP-4KEIUAR（`ssh desktop`）上跑 `cloud.py --local`：机制同下面的云端队列（bucket 是进度正本、边下边传边删、
核对后删本地），区别是日分片留在本地 `.parts`、`_parts` 拉回一次后清空；盘中月文件直接压 zstd 19（`--zstd-level 19`），
不再登记，Actions 的 theta-recompress 只消化存量 zstd 3。压缩跟不上（「在下 N 块」持续涨、SDK 槽占用掉下来）就把 `local_queue.cmd` 改回 `--zstd-level 3`。
设计见 `.agents/notes/implemented/process/2026-12-01-theta-local-download-actions-recompress.md`。

- 位置：`D:\theta\i`（稀疏检出 `IB2/download`、`IB2/sellput/explore/theta_standard`、`IB2/test`），venv 在 `D:\theta\i\.venv`（最新版依赖）。
- 网络走 mihomo TUN，不设代理变量；`uvx` 拉包用清华镜像（`local_queue.cmd` 里设）。
- 远程操作一律经 Git Bash（输出原样 UTF-8，不经 GBK 代码页）：`ssh desktop '"D:\Program Files\Git\bin\bash.exe" -s' <<'EOF' … EOF`；
  PowerShell 用 pwsh 7（`C:\Program Files\PowerShell\7\pwsh.exe`，默认 UTF-8）。cmd / Windows PowerShell 5.1 经 ssh 回传中文会乱码。
- 启动 / 注册（管理员）：`pwsh -NoProfile -File /d/theta/i/IB2/sellput/explore/theta_standard/local_queue_task.ps1`
  （计划任务 `ThetaQueue`，SYSTEM、开机自启、不限时长；循环跑到 `ALL_DONE`）。
- 看进度：`tail -n 5 /d/theta/i/IB2/temp/local_queue.log`（每分钟一行，UTF-8）。
- 停：`touch /d/theta/i/IB2/sellput/explore/theta_standard/STOP; schtasks //end //tn ThetaQueue`；
  恢复：删掉 `STOP`，`schtasks //run //tn ThetaQueue`（Git Bash 里 schtasks 的参数要写 `//`，免得被当成路径改写）。
- 更新代码：`git -C /d/theta/i pull`，再 `schtasks //end` + `//run`。
- 跑它时 Actions 的 theta-queue.yml 必须保持停用（同一 ThetaData 账户只能一个会话）。

## 云端队列（GitHub Actions，现行）

2026-12-01 晚曾搬到下载机，测速后切回（下载机经代理只有 Actions 的 1/3–1/5），见 `.agents/notes/implemented/process/2026-12-01-theta-1s-paused-back-to-actions.md`。
当时暂停的 1 秒批次 2026-12-03 改为全段下（B6，tick 不下），`manifest.PAUSED` 清空（机制保留：名单里的批队列默认跳过，`--only` 点名照样能跑），
见 `.agents/notes/implemented/process/2026-12-03-theta-1s-full-span-b6.md`。

`cloud.py` 在 Actions runner 上跑 B0–B6（B0 原由下载机上传，2026-12-01 下载机连不上 HF，改由云端补齐）：bucket 是进度正本（`thetadl --skip-remote` 跳过远端已有的块），下载、上传核对、
释放三线程互不等待，每轮最多约 5.5 小时，开头就派下一轮在并发组里排队接力。调度文件在默认分支 `.github/workflows/theta-queue.yml`。
断链与卡死另有两个看门狗（`watch.py`：默认分支 `theta-queue-watch.yml` 每轮结束触发；下载机计划任务 ThetaWatch 每 15 分钟，
带 `--stale` 取消状态评论 20 分钟不动的轮），cloud.py 的 guard 线程在内存不足或子进程 15 分钟无输出时重启下载子进程。
见 `.agents/notes/implemented/process/2026-12-02-theta-queue-watchdog-memory-guard.md`。
设计与取舍见 `.agents/notes/implemented/process/2026-12-01-theta-cloud-queue-actions.md`。

- 看进度：issue #10 上带 `<!-- theta-cloud-status -->` 的那条评论每分钟原地更新（进度条、速率、盘、ETA、告警）；
  Actions 日志每分钟一行同样内容。
- 手动起一轮 / 只跑某几批：`gh workflow run theta-queue.yml -R exusiai-team/i -f only="B1-1 B1-2" -f budget=60`
- 停：`gh workflow disable theta-queue.yml -R exusiai-team/i`，再 `gh run cancel` 在跑的那轮。只 cancel 不 disable 会被排着的下一轮和看门狗续上。
- 同一 ThetaData 账户只能一个会话：云端队列在跑时，下载机不能跑 `run.py` 下载（只同步可以）。
- 压缩：云端把盘中月文件先存 zstd 3（4 核上 zstd 19 会吃满 CPU 拖住下载），登记到 bucket `_meta/zstd3/`；
  `recompress.py`（默认分支 `.github/workflows/theta-recompress.yml`，每小时，4 片并行）把它们重压成 zstd 19，读回逐值比较后才覆盖。
  手动：`gh workflow run theta-recompress.yml -R exusiai-team/i`。
