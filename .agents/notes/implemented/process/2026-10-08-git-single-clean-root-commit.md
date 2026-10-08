# Agent Note: 仅保留一个干净的初始提交

Status: implemented

## Problem

仅在后续提交停止跟踪数据文件，不能移除其祖先提交中的数据。用户明确授权覆盖历史，要求只有一个干净提交，排除 `IB2/data/`、`IB2/sellput/explore/_cache/`、`IB2/sellput/explore/opt/_enriched/`、`IB2/sellput/explore/opt/out/` 与 `IB2/sellput/explore/weekend/`，避免推送这些目录的旧历史。

## Decision

以当前干净索引为文件树，通过不带父提交的 `git commit-tree` 创建一个新的根提交，用带旧值校验的 `git update-ref` 替换当前 `main` 分支。仓库只有一个分支、没有标签及远程跟踪引用；不创建指向旧提交的备份引用，不执行推送。

[Git 跟踪范围白名单](2026-10-08-git-tracking-allowlist.md) 的两目录范围以及数据、缓存、丰富化数据与研究输出的排除规则继续适用；本记录仅取代其中使用后续清理提交保留旧历史的做法。工作区及本地排除目录不删除、不重建。

## Alternatives considered

- 保留初始提交与清理提交：历史可追溯、无需改写分支，但旧缓存提交仍可达，不符合用户要求。
- 创建 orphan 分支再替换 main：也能产生独立根提交，但需要切换分支并操作索引；commit-tree 直接复用已核验的文件树，避免不必要的工作区变化。

## Consequences

所有分支与标签可达历史只含一个无父提交的干净根提交，正常推送该分支不会包含旧缓存提交。旧对象可能仍存在于本地 reflog 或不可达对象中，用于本地恢复；不执行全仓库 reflog 清空、垃圾回收或强制推送。若旧历史已在远端，本地重写不会自动修改远端历史。

## Verification

核验 `git rev-list --all --count` 等于 1，根提交没有父提交，所有引用可达路径仅位于 `.agents/` 与 `IB2/`，不含五个排除目录。核验本次停止跟踪的 100 个 weekend 文件仍存在、文件大小未变并匹配忽略规则，既有排除目录仍被忽略，工作区干净；按 Git 文件内容统计新提交总大小。

笔记门禁仍依赖宿主根目录的 npm 配置；根目录没有 `package.json`，不为此次 Git 历史改写引入新工具链。
