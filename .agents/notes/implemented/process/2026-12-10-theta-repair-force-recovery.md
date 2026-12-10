# Agent Note: theta-repair 独立强制恢复与分层硬上限

Status: implemented

## Problem

运行 48581878522 的 runner 在 2026-12-10 15:52:22 UTC 收到 shutdown signal，所有步骤结束，但 workflow 与 job 顶层仍为 in_progress，阻塞 thetadata-session 中排队的后继轮。15:52 后的评论不刷新不是单纯 PATCH 失败。普通结束接力与 runner 内的超时无法收拾已经退出的 runner；现场调用 force-cancel 返回 202 后，运行才收尾，48584190323 接上。

## Decision

补漏的业务预算默认仍为 900 秒；输入限定为 1–1200 秒整数，避免超出固定安全上限。进程由 GNU timeout 包裹，预算后宽限 180 秒，先 TERM，再宽限 30 秒 KILL；EXIT trap 清理 .env。job 上限为 25 分钟。派下一轮传递同一预算，失败明确告警，不阻止本轮实际补漏。

新增独立 theta-repair-watch 工作流：workflow_run 的 in_progress / completed 事件、每 5 分钟 cron 和手动入口；使用独立 concurrency 组，只读可信 main 上的脚本，不占 ThetaData 会话，无行情凭据。常驻巡检最多 30 分钟，每 30 秒检查工作流状态、所有活跃补漏运行及其 job。正常等待不算执行时间，按实际 job.started_at 算上限。

触发强制取消的两个明确条件：job 已完成，或 Complete job 与所有步骤均已完成但顶层仍挂住，且终止时间已过 120 秒；或者实际执行超过 26 分钟。只对 theta-repair 调用 force-cancel，不取消正常排队、不绕过会话锁。取消接受不等于收尾，后续仍核实顶层状态；运行与排队全空时才补派，动作前重读状态与队列。工作流停用时不取消、不派、不复活；API 失败可见，不能当成空队列。

## Related decisions

- [立即接力](2026-12-10-theta-repair-immediate-relay.md)：部分重叠，原决定继续有效，本篇补上失效运行强制释放；双向互链。
- theta-queue 的看门狗笔记：相邻但非同一工作流，保持原状，本次不修改普通下载队列。
- 检索活跃 proposed / implemented / rejected 中 repair、watchdog、看门狗、强制，没有其他同题提案需要取代或归档。

## Alternatives considered

- 只把 job timeout 从 90 分钟调低：改动小，对正常卡住有效；但本次 runner 已退出而控制面仍挂住，必须有独立进程请求 force-cancel。
- 只靠状态评论超时：实现直观；但 GitHub PATCH 503 和大文件重建也会让评论延迟，不能仅凭它取消健康下载，故以 job 终态和绝对运行时长判定。
- 只加每 5 分钟 cron：不常驻监看、消耗更少；但本仓库 cron 曾长期延迟，故用 workflow_run 事件启动主动巡检，cron 仅兜底。
- 取消后立即无条件新派：恢复快；但旧运行未真正释放时可能制造多余队列，故确认活跃与排队全空才补派。

## Testing

- 新增看门狗与工作流边界测试先因实现缺失报红，加入实现后通过。与原 repair / cloud / queue-watch 合计 97 个测试全部通过。
- 两分支 YAML、嵌入 shell 语法与 10 组预算边界通过；真实 GNU timeout 的 TERM 返回 124、忽略 TERM 后 KILL 返回 137。命令执行测试核对完整参数，并覆盖 0 / 124 / 137 三种退出后的凭据清理。
- 定向审查发现的续行转义问题已修正，命令执行测试覆盖该问题。真实 API dry-run 未误动健康队列。
- 事故现场 force-cancel 返回 202，旧轮已收尾、排队轮已开始并派出后继。云端看门狗的运行证据以部署后的 Actions 日志为准，不把离线模拟当成线上自动恢复实测。

## Consequences

GitHub 整体调度或 API 故障时仍无法承诺有界恢复，失败必须显示。独立看门狗需要额外 hosted runner 时长与 API 请求；固定上限可能终止很慢但还活着的单个文件操作，已上传的数据保留，未写回清单由后续轮重新核对。force-cancel 若 GitHub 接受却长期不生效，不绕过会话锁开第二个数据会话。待补总清单阶段末尾记账的行为不在本次改变范围。
