# IB2/live —— 实盘开发与提交规矩

本目录放 IB 实盘下单和手动策略的代码，以及实盘相关文档。规矩只有一句：**main 只进 PR，`i-live` 只跑 tag。**
实盘跑的永远是审过、能复现的版本。

## 一、目录约定

```
IB2/live/
  signal/     # 输入行情，输出目标仓位（标的、行权价、到期、张数）；下游只认这个结构
  broker/     # ib_async 适配层；另有 FakeBroker 供单测
  risk.py     # 硬闸门：标的白名单、单笔 / 总名义上限、日下单次数、kill switch
  journal/    # 本地订单 / 成交流水；启动时和 IB 持仓对账，不一致就拒绝下单
  manual.py   # 手动下单：preview → whatIfOrder 查保证金 → 输入 y 确认 → 下单
  config.py   # 默认 paper（4002）
  runs/       # 运行日志，不入库
```

## 二、与回测的关系

现阶段实盘管线和回测管线不统一，允许分开写，但要守三条：

1. **复制要注明来源**：需要的回测函数先复制过来，在注释里写清来源文件和 commit，例如
   `# copied from IB2/strategy/iwmw.py@e756b83`，等两边统一时可以按这条线索一一替换回去。
2. **决策留档**：每次实盘决策都记下输入（行情快照、RV、门槛）和输出（目标仓位），回测成熟后逐条重放，算出两边差多少。
3. **单向依赖**：`live/` 可以 import 回测代码，回测代码不能 import `live/`。

## 三、运行模式

| 模式 | 端口 | 行为 | 启用方式 |
|---|---|---|---|
| `dry` | — | 只打印订单 | 默认 |
| `paper` | 4002 | 模拟账户下单 | `--mode paper` |
| `live` | 4001 | 真实下单 | `--mode live` **且** 环境变量 `IB_LIVE=1`，缺一个都拒绝 |

账号和密码不进仓库，放在环境变量或仓库外的文件里。

## 四、提交规矩

| 内容 | 怎么进 main |
|---|---|
| 实盘代码（broker / risk / signal / manual） | 短分支 → PR → squash 进 main → 打 tag `live-YYYY-MM-DD` → `i-live` 切到该 tag |
| 盘中紧急修复 | 在 `i-live` 里从当前 tag 开 `hotfix/<slug>`，修好先本地切过去跑，同时开 PR；事后 squash 进 main 并打新 tag |
| 复盘、操作手册 | 攒成 PR 进 main 本目录，不留在分支上 |
| 日志、订单流水、成交回报 | 机器生成，一律 gitignore |

不做的事：

- 不在 main 上直接 commit，也不在 `i-live` 里改 main。
- 不开 `live/...` 这类长期分支，实盘版本用 tag 表示。
- 不在 `i-live` 里跑没打 tag 的提交（hotfix 是唯一例外，而且必须当天补上 PR）。

## 五、发布流程

```
# 开发：主仓库 E:\GithubProject\i，按 issue 开短分支、提 PR、squash 进 main
git tag live-2026-11-03 && git push origin live-2026-11-03

# 第一次部署
git worktree add ../i-live live-2026-11-03
# 升级
git -C ../i-live fetch --tags && git -C ../i-live checkout live-2026-11-10
```

上线前的检查清单：

1. 同一天的行情分别喂给 `signal` 和回测，张数、行权价一致（或差异在留档里有解释）。
2. 在 paper 账户上走通“查保证金 → 下单 → 撤单”。
3. journal 和 IB 持仓对账一致。
4. `IB2/test` 全部通过。
