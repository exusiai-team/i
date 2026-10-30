# IB2/live —— 实盘开发与提交规矩

本目录放 IB 实盘下单和手动策略的代码，以及实盘相关文档。规矩只有一句：**main 只进 PR，`i-live` 只跑 tag。**
实盘跑的永远是审过、能复现的版本。

## 一、目录约定

实盘框架统一用 NautilusTrader（2.0，IB 适配层），不另写 broker 层；IB 适配层的实测结论写在 `config.py` 的文档串里。

```
IB2/live/
  signal/       # 纯函数，不碰 Nautilus：输入行情与账户，输出目标单（行权价、张数、限价、挂单跟价）；可单测
    iwmw.py     #   IWMW 系开仓信号，机制函数直接 import scripts/plugin/weekday.py
    inputs.py   #   日线门槛输入（yfinance，与回测同源）与休市日历（ThetaData ref/calendar）
  strategies/   # Nautilus Strategy：取链、取报价、下 BAG 单、跟价、撤单
  config.py     # 运行模式、端口、IB 客户端配置、建 LiveNode
  journal.py    # 决策与订单流水 runs/<美东日期>.jsonl；启动对账由 Nautilus 做
  run.py        # 入口：python -m live.run --mode dry|paper|live
  tests/        # signal 的单测（链快照用真实报价）
  PERFORMANCE.md  # 开仓链路的耗时与提速
  runs/         # 运行日志与流水，不入库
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
