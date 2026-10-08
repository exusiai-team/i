# Agent Note: Git 跟踪范围白名单

Status: implemented

## Problem

工作区包含多个独立目录与本地配置。用户只要求跟踪 `.agents/` 和 `IB2/`，并排除 `IB2/data/`、`IB2/sellput/explore/_cache/`、`IB2/sellput/explore/opt/_enriched/`、`IB2/sellput/explore/opt/out/` 与 `IB2/sellput/explore/weekend/` 的全部内容。这些目录保留在本地，不进入 Git 文件树。

## Decision

根目录 Git 仓库只跟踪 `.agents/` 与 `IB2/`。根目录 `.gitignore` 默认忽略所有根目录条目，仅放行这两个目录，再单独忽略 `/IB2/data/`；该规则文件本身不跟踪，以保持严格的两目录边界。已跟踪的 `IB2/sellput/explore/.gitignore` 通过 `/_cache/`、`/opt/_enriched/`、`/opt/out/` 与 `/weekend/` 排除本地缓存、丰富化数据和指定研究目录。已入索引的排除目录通过 `git rm -r --cached` 停止跟踪，保留本地文件。历史处理由[仅保留一个干净的初始提交](2026-10-08-git-single-clean-root-commit.md) 接管；本记录的白名单与忽略策略继续适用。

## Alternatives considered

- 只运行 `git add .agents IB2`：操作最少，但后续 `git add .` 会纳入其他目录，也无法持续排除数据，因此使用持久忽略规则。
- 同时跟踪根目录 `.gitignore`：克隆后规则自动生效，但会增加两个指定目录之外的跟踪文件，因此遵守严格白名单，不跟踪该文件。
- 仅给已提交的缓存添加忽略规则：改动最少，但 Git 仍会跟踪已入库文件，因此同时移除索引，不删除本地缓存。

## Consequences

只有 `.agents/` 与 `IB2/` 下的非忽略文件进入暂存区；数据、缓存、`opt/_enriched/`、`opt/out/` 和 `weekend/` 全部忽略，其他根目录条目默认忽略。所有排除文件保留在本地。旧历史是否可达由单根提交策略约束，而非仅靠忽略规则保证。

根目录 `.gitignore` 不随克隆分发，新工作区需重新配置同样规则。忽略规则不防止人为使用 `git add -f`。

## Verification

`git check-ignore -v` 核验全部排除目录及其多级子路径。索引中五个排除目录的文件数为 0；新增排除的 `weekend/` 的 100 个文件保留在本地且文件大小未变，既有排除规则继续生效。单根历史与所有引用可达路径的检查见单根提交记录。

`npm run verify-notes` 无法执行：根目录没有 `package.json`。此记录不额外引入 npm 工具链。
