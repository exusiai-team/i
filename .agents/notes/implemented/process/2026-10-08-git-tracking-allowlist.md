# Agent Note: Git 跟踪范围白名单

Status: implemented

## Problem

工作区包含多个独立目录与本地配置。用户只要求跟踪 `.agents/` 和 `IB2/`，并排除 `IB2/data/`、`IB2/sellput/explore/_cache/`、`IB2/sellput/explore/opt/_enriched/`、`IB2/sellput/explore/opt/out/` 与 `IB2/sellput/explore/weekend/` 的全部内容。这些目录保留在本地，不进入 Git 文件树。

## Decision

根目录 Git 仓库的内容以 `.agents/` 与 `IB2/` 为主。根目录 `.gitignore`（已跟踪，`git ls-files .gitignore` 可见）第一行 `/*` 默认忽略所有根目录条目，仅放行这两个目录，再逐条忽略：

- `/IB2/data/`、`/IB2/scripts/_cache/`：原始数据与回测缓存；
- `__pycache__/`、`*.pyc`；
- 探索的中间产物（`IB2/AGENTS.md` 二的 Git 约定）：`/IB2/sellput/explore/**/` 下的 `*.log`、`*.txt`、`*.json`、`*.parquet`、`*.pkl`；
- `/IB2/temp/`：本地临时 worktree 与草稿。

已跟踪的 `IB2/sellput/explore/.gitignore` 通过 `/_cache/`、`/opt/_enriched/`、`/opt/_enriched_*/`、`/opt/out/` 与 `/weekend/` 排除本地缓存、丰富化数据和指定研究目录。已入索引的排除目录通过 `git rm -r --cached` 停止跟踪，保留本地文件。历史处理由仅保留一个干净的初始提交接管；本记录的白名单与忽略策略继续适用。

白名单之外，只有根 `.gitignore` 与 `.claude/settings.json`（项目级设置）被显式纳入索引；其余根目录条目都不入库。顶层 `IB/`（早期的单账户脚本与定价代码）只存在于本机，不跟踪，也不在笔记范围内：笔记只记 `IB2/` 与仓库流程。根 `AGENTS.md` 同样不入库，所以工具规则另写在 `IB2/AGENTS.md`。

## Alternatives considered

- 只运行 `git add .agents IB2`：操作最少，但后续 `git add .` 会纳入其他目录，也无法持续排除数据，因此使用持久忽略规则。
- 不跟踪根目录 `.gitignore`：最强的理由是保持严格的两目录边界，不在指定目录之外增加跟踪文件。否掉：不跟踪就无法随克隆分发规则，新工作区要手工重配，中间产物与 `/IB2/temp/` 的忽略也靠不住，因此该文件显式纳入索引。
- 仅给已提交的缓存添加忽略规则：改动最少，但 Git 仍会跟踪已入库文件，因此同时移除索引，不删除本地缓存。

## Consequences

只有 `.agents/` 与 `IB2/` 下的非忽略文件（加上根 `.gitignore`、`.claude/settings.json`）进入暂存区；数据、缓存、`opt/_enriched/`、`opt/out/`、`weekend/`、探索的中间产物和 `IB2/temp/` 全部忽略，其他根目录条目默认忽略。所有排除文件保留在本地。旧历史是否可达由单根提交策略约束，而非仅靠忽略规则保证。

根目录 `.gitignore` 随克隆分发，新工作区自动带上这些规则。忽略规则不防止人为使用 `git add -f`；也因为 `/*` 挡住了其他根目录条目，新增根级文件（含新增的被跟踪规则文件）必须显式 `git add -f`。

## Verification

`git check-ignore -v` 核验全部排除目录及其多级子路径。索引中五个排除目录的文件数为 0；新增排除的 `weekend/` 的 100 个文件保留在本地且文件大小未变，既有排除规则继续生效。单根历史与所有引用可达路径的检查见单根提交记录。

`npm run verify-notes` 无法执行：根目录没有 `package.json`。此记录不额外引入 npm 工具链。
