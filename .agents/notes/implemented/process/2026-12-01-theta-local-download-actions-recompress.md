# Agent Note: issue #10 的下载搬回下载机（cloud.py --local），下载机直接压 zstd 19，Actions 只消化存量 zstd 3

Status: implemented

> 当晚测速后下载又回到 Actions、1 秒批次暂停，见 [1 秒暂停与回到 Actions](2026-12-01-theta-1s-paused-back-to-actions.md)。本篇的 `--local` 机制与理由仍成立，换回下载机时照用；「现在由下载机跑」这一事实已不成立。

## Problem

[云端队列](2026-12-01-theta-cloud-queue-actions.md) 把 B0–B4 下载搬到 GitHub Actions 后，2026-12-01 当天暴露出三类问题：

- **慢**：B2（1 秒报价带）在 runner 上每次 SDK 调用 0.8–1.0 s，约 19–24 万行/秒，进度条连续几轮停在 0/48。
- **不可控**：一个 run 卡在 queued 状态，取消、强制取消、删除都被 GitHub 拒绝；被取消的 run 丢日分片
  （6.6 GB + 1.9 GB + 2 GB）；重压作业把 16 GB 的 runner 撑爆过。
- **每轮从头来**：每轮都要列全部远端，拉回 `_parts`，并重下没写完的月份。

用户（2026-12-01 晚）定：下载和上传回到下载机 DESKTOP-4KEIUAR 本地做，Actions 只做定时 zstd 19 重压。
下载机现在由 mihomo TUN 接管网络（不再按程序设代理变量），实测直连 HF 拉 `_parts` 76 MB/s。

## Decision

- **入口不变，加 `--local`**：下载机跑同一份 `IB2/sellput/explore/theta_standard/cloud.py --local --zstd-level 19`。bucket 仍是
  进度正本，照旧用 `--skip-remote` 跳过远端已有的块，核对后删掉本地盘中文件。`--local` 改三处：
  - 上传线程不每 180 s 推 `_parts`；
  - 收尾不调 `stash_parts`；
  - 开跑调 `restore_parts` 拉回 Actions 留下的日分片（本地已有的任务目录跳过），拉回成功后 `clear_remote_parts`
    用空目录 `sync --delete` 清空远端 `_parts`。

  下载机的盘不会丢，日分片留在本地 `.parts`，下一轮 thetadl 直接续下。第一版没清远端，每轮开跑都要把 `_parts`
  整份重下一遍（2026-12-01 是 14.5 GB，其中只有 2 个任务目录还有用，其余月份远端早已写完）。
- **压缩**：下载机直接把盘中月文件压成 zstd 19（用户 2026-12-01 定）。`ZSTD == 19` 时不登记 `_meta/zstd3/`；
  Actions 的 theta-recompress 只消化已经登记过的存量 zstd 3 文件，消化完就没事可做。zstd 19 在 thetadl 的写盘池里压
  （4 个写盘线程，和网络槽解耦），压缩长期跟不上、积压到上限才会让网络等。估算：zstd 19 每 100 万行约多 1.5 秒 CPU，
  B2 约 20 万行/秒只要约 0.3 核，最重的 B1 trade-quote 在 4 核 runner 上吃满、16 核约有 4 倍余量。
  验收：切换后看 CPU、「在下 N 块」不持续上涨、SDK 槽占用保持约 100%；不满足就切回 `--zstd-level 3`，重压链路仍在。
- **常驻**：`local_queue.cmd` 循环跑 `cloud.py --local --zstd-level 19 --budget-min 1440 --report`，直到出现 `ALL_DONE`
  或 `STOP` 文件，日志写到 `IB2/temp/local_queue.log`。`local_queue_task.ps1` 注册计划任务 `ThetaQueue`，配置如下：
  - 以 SYSTEM 身份运行，开机自启；
  - 不限运行时长（schtasks 默认 72 小时会停）；
  - 已在跑就不重复起，失败后重启 3 次。

  脚本里写死 `C:\Users\Administrator`，SYSTEM 下也能找到 uv 和 HF token（`HF_HOME`）。
- **网络**：不设 `HTTPS_PROXY`，HF、GitHub、ThetaData 都走 TUN。PyPI 直连超时，所以 `uvx hf` 拉包设
  `UV_INDEX_URL` 为清华镜像。
- **依赖用最新版**（用户定）：下载机 venv 装 `thetadatadx-py` 0.11.0、polars 2.2.0、pyarrow 26.0.1、psutil 7.2.2，
  不跟 workflow 锁的 0.10.0。
- **Windows 适配**：没有 `/proc` 与 SIGSTOP，有 psutil 时退回 psutil，补上三项：
  - CPU 占用（`cpu_times`）；
  - 网速（`net_io_counters`）；
  - 盘余低于 10 GB 时暂停下载子进程（`suspend` / `resume`）。

  没装 psutil 时这三项的行为与旧代码相同。
- **`R.hf` 加超时**：超过 `THETA_HF_TIMEOUT` 秒（默认 3600）抛 `RuntimeError`，按失败重试。下载机经代理时出现过同步卡死近 2 小时。
- **Actions**：`theta-queue.yml` 保持停用（2026-12-01 已 disable，在跑的 run 46623673654 已取消）；
  `theta-recompress.yml` 按每小时的 cron 继续跑，不再由 theta-queue 收尾顺带派发。
- **单会话**：下载机跑 `ThetaQueue` 时，不能再启用 theta-queue，否则两边抢同一个 ThetaData 账户的会话。

## Alternatives considered

- **继续用 Actions 下载**：最强的理由是 runner 不经代理、分钟数不计费，被杀了下一轮也能按远端文件续上。
  否掉：当天的慢和不可控都出在 runner 和 GitHub 调度上（幽灵 run、取消丢数据、OOM），我们改不了；下载机换成 TUN 后，
  当初搬走的理由（代理上传 3–4 MB/s、节点一抖就断）已经不成立。
- **下载机用旧的 `run.py --sync --free`**：脚本现成，是下载机原来的入口。否掉：它整批下完才同步，进度存在 `state.json`，
  不看远端；Actions 已经上传的 B0–B2 块，它会当成没下过。`cloud.py` 以 bucket 为准、边下边传，两边可以无缝交接。
- **保持 zstd 3 + Actions 定时重压成 19**：最强的理由是压缩在另一台机器上，永远不可能拖慢下载。否掉：每个盘中月文件
  多一轮「下载 zstd 3 → 重压 → 再上传」，bucket 里有几个小时是大 13–15% 的中间态，还要维护登记、重压、防 runner
  爆内存这一整套；当初选 zstd 3 是因为 4 核 runner 算力不够，16 核下载机没有这个约束。重压链路保留，压缩跟不上时切回即可。
- **按程序设代理变量（`HTTPS_PROXY=127.0.0.1:7890`）**：TUN 没开时也能连上 HF。否掉：用户定走 TUN；thetadatadx
  会不会认代理变量没验证过，设了反而多一个变数。

## Consequences

- 收益：
  - 进程常驻，取消或重启都不丢已写成的日分片；
  - 不用每轮重新列远端；`_parts` 只拉回一次、拉完就清；
  - 盘中月文件一次写成 zstd 19，不再有重压往返；
  - 16 核 / 32 GB 的机器比 4 核 runner 宽裕，下行实测 76 MB/s；
  - 卡住的话能 ssh 上去直接看进程和日志。
- 代价：
  - 下载机关机或断网，队列就停（计划任务开机会自启）；
  - issue #10 的状态评论要在下载机装 gh 并登录才会更新，没装时 `--report` 静默跳过，进度看 `local_queue.log`；
  - thetadatadx 0.11.0 与 Actions 上的 0.10.0 版本不一致（下载机上跑过离线单测：tdxclient、thetadl、cloud 共 55 项通过）。
- 测试：`IB2/test/test_theta_cloud.py` 新增三项：
  - `test_uploader_checkpoints_parts_only_on_actions`：`--local` 时不中途推 `_parts`，Actions 上照推；
  - `test_hf_timeout_raises_runtime_error`；
  - `test_clear_remote_parts_syncs_empty_dir_with_delete`：空目录 `sync --delete`，失败只告警。
