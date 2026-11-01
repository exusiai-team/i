# IB2/live —— IB 实盘

按回测里的策略（现在是 IWMW）在 IB 上出单：dry 只看理想挂单价、手动下单时参考，paper 在模拟账户自动下单，live 真实下单。
改代码的规矩写在 [AGENTS.md](AGENTS.md)。

## 一、准备

1. 开 IB Gateway：paper 端口 4002，真账户 4001，界面语言用英文（中文界面下 IB 会拒绝改单）。
2. 照 `live/.env.example` 建 `live/.env`（不入库）：`IB_ACCOUNT`（模拟 `DU…`）、`IB_LIVE_ACCOUNT`（真账户 `U…`）；
   只有 `--mode live` 才加 `IB_LIVE=1`。
3. 在 `IB2/` 目录跑 `uv run python -m live.main --doctor`，全是 ok 再开跑。

## 二、运行

| `--mode` | 端口 | 行为 |
|---|---|---|
| `dry`（默认） | 4002，`--gateway live` 改 4001 | 出目标单，挂单期内实时显示理想挂单价，不下单 |
| `paper` | 4002 | 模拟账户下单、跟价、到期撤单 |
| `live` | 4001 | 真实下单；还要 `IB_LIVE=1` |

```powershell
uv run python -m live.main --doctor                        # 自检：账号、网关端口、时区别名、残留挂单，一项一行
uv run python -m live.main                                 # IWMW dry：当天该开就等到 13:30 美东出单
uv run python -m live.main --gateway live                  # 连真账户网关看价，仍不下单
uv run python -m live.main --mode paper --stream iwm_fri2_d25_w2 --qty 1   # paper 试单：20 秒后开 1 组
uv run python -m live.main --strategy drill                # 周末演练，任一 FAIL 退出码 1
uv run python -m live.main --strategy pair --secs 300      # BTC / ETH 看价 5 分钟
```

全部参数：`uv run python -m live.main --strategy <名字> --help`。

IWMW 一天的流程：启动时按前一交易日日线判门槛 → 开仓前 2 分钟按 IWM 现价取到期 E 的链 →
13:30 按快照选腿、定张数（权重、在场亏损、尾部预算三道上限，扣掉账上持仓）→ 挂单到 13:59 的下一分钟。
限价从中间价逐步让向对手价，收的权利金不低于下单时对手价的 0.85 倍；dry 显示的理想价和真单跟价是同一条公式。
paper / live 同一天同名 Job 只下一次（`--allow-repeat` 例外）。

终端只显示事件行和挂单面板；Nautilus 的全量日志在 `live/runs/nautilus-<日期>.log`，决策与订单流水在 `live/runs/<美东日期>.jsonl`。

## 三、常见报错

| 现象 | 原因 | 怎么办 |
|---|---|---|
| dry 不出报价，日志有 10197 | 真账户网关或手机登录着，paper 的行情被停 | `--gateway live` 看价 |
| 326 | client_id 被另一个还连着的进程占了 | 关掉它，或换 `--client-base` |
| `unrecognized IB Gateway timezone "…"` | 网关报的 Windows 时区名没登记 | 加进 `broker/node.py` 的 `IBAPI_TIMEZONE_ALIASES`，分号隔开 |
| 启动对账失败、没有原因 | 当天有 rc8 没加载的价差合约 | 开 TRACE 看最后收到的 IB 消息号，见 [PERFORMANCE.md](PERFORMANCE.md) 三 |
| 进程退出后 IB 上还挂着单 | 进程被杀，DAY 单要到收盘才失效 | `--doctor` 列出残留单，用同一个 client_id 连上去撤 |

## 四、提交与发布

规矩：**main 只进 PR，`i-live` 只跑 tag。**

- 实盘代码：短分支 → PR → squash 进 main → 打 tag `live-YYYY-MM-DD` → `i-live` 切到该 tag。
- 盘中紧急修复：在 `i-live` 从当前 tag 开 `hotfix/<slug>`，先本地跑，同时开 PR，事后 squash 进 main 并打新 tag。
- 不在 main 直接 commit，不开长期分支，`i-live` 不跑没打 tag 的提交（hotfix 除外，当天补 PR）。
- 日志、流水、成交回报一律不入库。

```
git tag live-2026-11-03 && git push origin live-2026-11-03
git worktree add ../i-live live-2026-11-03                                        # 第一次部署
git -C ../i-live fetch --tags && git -C ../i-live checkout live-2026-11-10        # 升级
```

上线前：同一天行情喂给 signal 和回测，张数、行权价一致；paper 上走通下单 → 撤单；流水与 IB 持仓对账一致；`IB2/test` 全过。
