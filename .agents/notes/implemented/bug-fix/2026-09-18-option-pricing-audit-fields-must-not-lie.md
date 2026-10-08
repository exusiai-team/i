# Agent Note: 定价模块的加固：审计字段不许撒谎，边界不许静默

Status: implemented

## Problem

`IB/option_pricing.py` 成为唯一实现（见
[期权定价收敛为一个模块、一个入口](../architecture/2026-09-18-option-pricing-single-module.md)）
之后，只读评审找出 8 处确定缺陷。它们的共同形状是「**输出看起来正常，但审计字段与实际
发生的事不一致**」，而本模块的用途是拿去挂单，调用方没有别的办法判断结果可不可信：

1. `implied_vol` 的二分区间是 `[1e-4, 5.0]`，区间外的价格**返回端点值**。深实值薄合约的中间价
   贴着内在价值，于是 `iv = 5.0` 被当成有效 IV 一路用下去。实测 `S=100, K=50, T=1/365, q=0`
   时整个区间只映射到价格带 `[50.0058, 50.0287]`，`mid >= 50.0287` 就给 `5.0`。
2. 形状锚的残差过滤在「恰好 `degree+2` 个行权价」时恒失效：最小二乘是恰定插值、`resid` 恒 ≈0，
   于是这种僵硬拟合被判成「最健康」；同时没有任何地方检查目标的 `k` 是否落在锚的支撑内。
   结果是**外推出来的形状**配着 `resid=0.00000` 的审计字段。
3. 调用方传入的 `nan` spot 不校验（只校验从 IB 取回来的那个），`max(nan, 1e-4)` 也拦不住，
   于是返回一条 `price=nan`、希腊字母全是 `nan` 的 Quote。
4. `qualifyContracts` 一抛瞬时异常，就把整批行权价写成「不存在」缓存起来，之后**整个进程**
   都读不到那条链，而且 except 吞掉了真正的原因。
5. 离线分支把 `price_local` 设成 `price`，于是 `engine_gap` 返回 `0.0` —— 读起来像「两个引擎一致」，
   实际 IB 根本没被问过。
6. CLI 离线路径用 `q = args.q or 0.0`，而 API 会查 `KNOWN_DIVIDEND_YIELD`，同一次定价差 F≈0.2%。
7. `_build_anchors` 的异常文案让调用方「详见 `provenance.anchors`」，但那个字段在抛出之前
   根本不会被赋值。
8. `read_chain` 的订阅没有 `try/finally`；目标合约读取硬编码 `ib.sleep(8)`，不吃 `wait` 参数。

两个更靠主路径的问题经实测确认：`4` 和 `2` 的组合意味着**流动性差的标的**（本模块
的主要服务对象，锚链常常只有 4 个行权价）可能拿到一条由外推决定的水平项，而 `resid` 完全看不出来。
实测 `fit_smile` 在 4 点、`k=0` 落在支撑外时会给出 `atm_iv=-0.098171` 或 `+1.214656`，
`_build_anchors` 又照收，随后 `term_iv` 里 `v > 0` 的过滤把它**静默丢掉** ——
审计里的锚数与实际使用的锚数对不上。

## Decision

边界上的失败一律显式化，审计字段一律与事实一致：

- **`implied_vol` 区间外返回 `nan`**，不再返回端点值。`nan` 的含义写进 docstring：
  「这个价格在可解区间里没有根」，不是「接近端点」。下游本来就在过滤 `nan`，
  所以饱和值不再冒充 IV（QQQ 链上原本会出现 `IV=5.0000` 的那批深实值行，现在被过滤掉）。
- **形状锚三层守卫**：候选门槛 `degree+3`（残差才有意义）；若目标 `k` 落在锚的支撑外，
  记 `shape_extrapolated=True` 并附 `shape_warning`（含外推距离）；`shape_k_support` /
  `shape_n_points` 一并进 provenance。
- **水平锚也要守卫**：拟合出的 ATM IV 必须有限且 > 0，否则该锚记为跳过（原因写清是
  「ATM 在支撑外时 `value(0)` 是外推」）；恰好 `degree+2` 的锚标成
  「仅水平（恰定拟合，残差无意义，不参与形状）」，只有 `k=0` 在支撑外时才追加
  「ATM 在支撑外（水平也是外推）」与 `atm_extrapolated=True`。这样 `term_iv` 收到的锚
  就是审计里列出的锚。
- **入口拒绝 `nan`**：`ideal_price` 与 `price_option` 的显式 spot、以及算出来的 `nan` IV，
  都在入口抛 `ValueError` / `RuntimeError`；已到期分支缺 spot 同样抛错（不再返回 `nan` 的 Quote）。
- **缺行权价缓存抗投毒**：只有 qualify 正常返回、结果里确实缺那些行权价时才写
  `_MISSING_STRIKES`；异常路径只把异常对象存进私有 `_LAST_QUALIFY_ERROR` 供诊断。
- **离线 `engine_gap` 是 `None`**（`price_local=None`），CLI 标签改成「本地 − IB」且为 `None`
  时不打印；CLI 与 API 的 `q` 默认值统一走 `KNOWN_DIVIDEND_YIELD`。
- **留痕补全**：目标合约写出 `target_qualified` / `target_note`；负 IV 被夹取时写
  `iv_before_clamp` / `iv_clamp_warning`；锚全部失败时异常消息里带审计摘要
  （每个到期日一行：有效行权价数 / resid / 跳过原因）。
- **订阅都关**：`read_chain`、`read_spot`、`_read_target` 的行情订阅一律 `try/finally` 取消；
  `_read_target` 吃调用方的 `wait`。
- **`selfcheck()` 不用 `assert`**：检查一律写成显式 `raise AssertionError`，所以 `python -O`
  下它不会被整段优化掉却仍打印「全部通过」；上面每一条都有一项对应检查，模块内裸 `assert`
  计数为 0。

## Alternatives considered

- **IV 越界就返回端点值，把「是不是饱和」交给调用方判断** —— 最强理由：不改公开函数的返回语义，
  下游已经有一层 `nan` 过滤，谁需要端点值谁自己判。未选：这正是当初出错的写法 ——
  「调用方应该判断」在没有信号的返回值上无法执行，`market["iv"]=5.0` 已经进了定价。
- **把「恰好 `degree+2` 个行权价」的锚整条丢掉** —— 最强理由：
  这种拟合的残差没有意义，干脆别用，规则最简单。未选：本模块主要服务的流动性差的标的常常
  只有 4 个行权价，整条丢掉会让 `price_option` 直接报「没有可用的锚」；残差没有意义只说明
  它不能定**形状**，ATM IV 仍能定**水平**。形状那一层单独把关就够了。
- **所有 ATM 在支撑外的锚一律拒绝** —— 最强理由：外推得到的水平项不应参与定价，规则更硬。
  未选：支撑外的 `value(0)` 并不总是垃圾（实测 `F=100 / K=(90,99,101,110)` 这类正常链的
  ATM 就在支撑内，问题只出现在 4 点恰定且 `F` 远离行权价时）；一律拒绝会把可用锚一起砍掉。
  所以线划在「值必须可用」（有限且 > 0），「是外推」只标记。
- **去掉 `_MISSING_STRIKES` 缓存** —— 最强理由：缓存本身就是这个 bug 的来源，不要它最省心。
  未选：一条链有 60 多个行权价、多个到期日，每次都重新 qualify 的代价是实打实的；
  改成「异常路径不写入」已经消掉投毒。
- **建 `tests/` + pytest 覆盖这些边界** —— 最强理由：按函数组织断言、能被 CI 挑着跑，
  比往 `selfcheck()` 里塞更像正规工程。未选：仓库没有测试基建，而 `selfcheck()` 已经是
  notebook 与 CLI 共用的入口，挂在它上面能立刻被两个 notebook 跑到；条数再涨就该重访
  （这一点与
  [自检里加一条离线端到端（合成链留一）](../testing/2026-09-18-offline-end-to-end-synthetic-loo.md)
  记录的是同一个取舍）。

## Consequences

- **收益**：审计字段现在不会撒谎 —— 离线路径不再报「引擎差 0.0000」，形状与水平的外推各自
  有明确字段，`term_iv` 用的锚与审计列出的锚一致。饱和 IV、`nan` spot、瞬时 qualify 失败
  这三类「看起来正常」的结果全部变成显式失败。`--selfcheck` 在 `-O` 下也真的会跑断言
  （实测：注入恒返 5.0 的 `implied_vol` 后新实现抛 `AssertionError(4.9)`，旧实现在 `-O` 下
  仍然打印「全部通过」）。
- **代价与已知上限**：`selfcheck()` 与模块都因这些守卫变长；
  错误记录仍**不按请求归属**（锚失败时那条 `200: 未找到该请求的证券定义` 其实来自不存在的
  行权价，不是真正的原因）；`_LAST_QUALIFY_ERROR` 在 qualify 成功后会被清掉，同一条链
  「先失败后成功」的早期诊断会丢；恰定锚的 ATM 若是正值的可疑外推，只标记不拒绝；
  只剩恰定链时形状会来自一条没有残差证据的拟合，此时 `shape_n_points=4` 是唯一线索。
- **重访触发**：若发现锚的水平项外推真的造成了定价偏差，就把「ATM 在支撑外」从标记改成拒绝；
  若公开面需要被别的服务 import，就拆包并引入真正的测试套件。

## Verification

- `python option_pricing.py --selfcheck` —— 36 条全绿（普通与 `-O` 两种模式）。本篇对应的
  检查行含实测值：`IV 区间外反解 nan（上端价 BS(σ=5)=50.0287，区间内 4.6671）`、
  `离线 engine_gap None`、`nan spot 两条入口都抛 ValueError`、
  `形状锚门槛 恰定点数 n=4 不入选，选中 20261120（n=5，k 在支撑内）`、
  `形状锚外推 shape_extrapolated=True，支撑 [-0.0618, +0.0382]`、
  `缺失行权价缓存 异常路径不写入；正常路径只记 [205.0]`、
  `仅水平锚（恰定拟合，残差无意义，不参与形状）`、
  `水平锚守卫 4 点链 ATM 在支撑外 -> 拒绝（atm_iv=-0.134568）；0 在支撑内 -> 仍做水平锚（atm_iv=0.217258）`、
  `已到期缺 spot 抛 ValueError`、`负 IV 夹取 iv_before_clamp=-0.3000 -> 1e-4`。
- CLI 离线实跑：`--offline-spot 193 --anchor-iv 0.28 --anchor-T 0.25` 给 `price=3.3844`
  （旧 CLI 默认 `q=0` 时是 3.5189），且离线时不再打印引擎差那一行。
- 两个 notebook 在收盘前用实时数据实跑通过（`qqq_algorithm_validation.ipynb` 不带
  `--allow-errors`，11 格；`rtx_option_pricing.ipynb` 走 live → 离线回退，12 格）。
  收盘后 RTX 的锚链报价全空时，函数报出「没有读到一个可用的锚」并附审计，
  notebook 按设计退到 `MODE=offline` —— 这是环境问题被如实报出来，不是静默产出空结果。