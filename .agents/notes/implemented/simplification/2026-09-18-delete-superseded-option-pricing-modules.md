# Agent Note: 删除三份被取代的定价模块，以及并入后零调用方的 SVI 与已实现波动率

Status: implemented

## Problem

`IB/illiquid_pricing.py`、`IB/iv_anchor.py`、`IB/rtx_price.py` 的内容与公共模块
（见 [期权定价收敛为一个模块、一个入口](../architecture/2026-09-18-option-pricing-single-module.md)）
重叠：同样的 BS、同样的 IV 反解、同样的 `ib_async` 补丁，只是参数默认值和副作用不同。
留着它们等于承认第二处真相 —— 公共模块改了口径，这三份不会跟着改，而且没人会注意到。

麻烦有两层：

- 删除不可恢复（当时没有可回退的副本），而这三份文件里确实有公共模块没有的东西：
  SVI 切片（`SviSlice` / `fit_svi` / `butterfly_g` / `check_slice_arbitrage` / `VolSurface`）、
  已实现波动率 `RealizedVol`（EWMA / Parkinson / Yang-Zhang / HAR）、`price_curve`。
  不能直接丢，于是先按「并入」处置。
- 并入之后它们**一次都没被用过**：主路径的波动率形状走 `fit_smile` 的多项式微笑，
  `price_option` / `ideal_price` / `loo_smile_validation` 都不碰 SVI；`RealizedVol` 没有任何
  调用方、notebook 或测试引用；CLI 的 `--curve` 走的是 `ideal_price`，从来没调用过
  `price_curve`。它们还挂在 `__all__` 里，从公开面看像是「本模块的一等能力」，而这段
  从旧模块搬来、搬完没人看的代码，会在有人改 `bs_price` 或 `year_fraction` 口径时被顺手改成
  不一致的样子，且没有任何测试会红。

## Decision

三个文件已删除，**没有任何一项能力被保留**：

- `IB/illiquid_pricing.py`、`IB/iv_anchor.py`、`IB/rtx_price.py` 整个文件删除；
- 曾经并入公共模块的 SVI 切片 / 曲面、`RealizedVol`、`price_curve` 随后也整段删除
  （约 250 行），`IB/option_pricing.py` 里不再有这些符号；
- `__all__` 现在是 30 个名字，全部有真实调用方；
- 模块 docstring 保留三个旧文件名与「SVI 与已实现波动率并入后又整段删掉」的说明，并写明理由
  （零调用方）—— 那是历史说明，不是兼容入口；
- `_load_polars` docstring 不再指向已删的 `fit_svi`，改成「惰性导入的既有先例」；
- 模块内的节号**不是连续的**：现有 1–11 外加 §2.5（美式定价）、§8.5（用 IB 模型价反解等效 carry）、
  §9.5（快照），§8 入口排在 §8.5 之后。这些是各自功能加进来时留下的，本次没有重新编号。

SVI / `RealizedVol` 的删除已经过 owner 确认：被问「确认删除 / 恢复并接到 illiquid 路径 /
恢复成单独模块」时选了**确认删除** —— 所以「以后要用」这条重访触发是明确的下次开工，
不是「其实还留着」。

## Alternatives considered

- **保留三个文件作为兼容 shim（`from option_pricing import *`）** —— 最强理由是外部脚本
  或没被检索到的 notebook 若 import 过它们，删除就会当场炸；而删除不可逆。未选：以
  `*.py` / `*.ipynb` / `*.md` 全库检索，只有公共模块 docstring 提到这三个名字，零调用方。
  shim 在没有调用方时价值是负的 —— 多一层需要维护、且会掩盖「已经没人用」这个事实。
- **保留文件但改为 re-export 公共实现** —— 最强理由是既保住 import 路径又保住一处实现，
  是纯收益。未选：同上，零调用方；而且它会让后来的人以为这里还有实现，继续往里面加东西。
- **原地不动，只新增公共模块** —— 最强理由是完全无风险，不需要判断等价。
  未选：用户要的就是「整理清理」；三份旧实现会各自漂移，公共模块也就白建了。
- **顺手把 `IB/0824.ipynb` 里那份 BS 也并进来** —— 最强理由是它同属「第五份 BS」，
  一次清干净。未选：那是没有被本轮验证覆盖的 notebook，改动它的收益要单独证明；
  本次只在 Consequences 里记下这个已知缺口。
- **把 SVI / `RealizedVol` 留着当「以后做 illiquid pricing 的备料」** —— 最强理由：真实需求确实
  存在（没有流动邻居时期权怎么定价），SVI 的 raw 无套利条件、`RealizedVol` 的四个估计量都是
  现成实现，删了将来要重写。未选：这份代码从并入起**零调用、零测试**；「以后可能用」正是这份
  仓库定价实现从 1 份膨胀回多份的原因。真要接的时候按当时的准确口径重写更便宜。
- **只从 `__all__` 里拿掉、代码改私有（`_` 前缀）留在文件里** —— 最强理由：公开面干净、
  代码不丢、零风险。未选：`_` 前缀不阻止引用，只是假装它不再是 API；这段代码留在同一文件里
  仍会跟着每次口径改动被误改。删与不删的分界应该是「有没有人在跑它」。
- **把 SVI 接到主路径上（illiquid 时真的走 SVI 拟合）** —— 最强理由：这才是当初并入的初衷，
  多项式微笑的支撑外只是「连续但不保证有意义」，SVI 至少能给出全域无蝶式套利的形状。未选：
  没有任何证据说明主路径需要它，本轮要的是「去掉过时代码」；要接就先写 proposed 并给出
  LOO 证据（现有 `loo_smile_validation` 就是为此准备的），属于独立一次改动。
- **删掉，但把 SVI 单独留成 `IB/svi.py`** —— 最强理由：既不在主模块里留死代码，又保住
  「一份实现」的纪律。未选：与本次收敛方向相反（用户要单文件），而且零调用方的「独立模块」
  比零调用方的死代码更难被发现 —— 检索「谁在用」的答案会变成「没人，但它在自己的文件里」。

## Consequences

- **收益**：`IB/` 下的定价实现从 4 份（3 个模块 + 公共模块）收敛到 1 份，口径不可能再分叉；
  检索「改这个公式要动哪几处」的答案是唯一的。`__all__` 里只剩真正有人调用的入口，
  「这个符号是公开能力」这句话不再有假。
- **代价与已知上限**：删除不可逆，仓库内不再有 SVI 的无套利条件、`RealizedVol` 四个估计量和
  `price_curve` 的副本。「已实现波动率」这条线现在是**没有实现**的状态，不是「有但没人调」。
  `IB/0824.ipynb` 内仍嵌有一份 Black-Scholes 实现，本次没有动它；模块节号不连续，需要的话
  另行整理。
- **重访触发**：①要给「没有流动邻居」的期权定价，或要拿 SVI 与多项式微笑比形状时，按当时的
  准确口径重写，并按 proposed → implemented 的规矩走一遍；②再在任何 notebook 里发现内嵌的
  BS / IV 反解，就按同一规则并进来并删除。

## Verification

- 全库检索 `rtx_price|iv_anchor|illiquid_pricing`，只剩 `IB/option_pricing.py` 的模块 docstring
  与笔记中的文字提及；`Get-ChildItem IB\*.py` 不再列出这三个文件。
- 删 SVI / `RealizedVol` 前全库检索 `SviSlice|RealizedVol|VolSurface|fit_svi|price_curve|
  butterfly_g|check_slice_arbitrage`：命中只有 `IB/option_pricing.py` 与笔记的文字提及，
  notebook（JSON）与其它 `.py` 一处都没有；删除后 `IB/option_pricing.py` 里只剩说明文字。
- `Grep curve` 证明 CLI 的 `--curve` 走 `ideal_price`，没有调用过 `price_curve`。
- 删除没有带死导入：`Iterable` 仍被 `monthly_expiries` / `fit_smile` 使用，`field` 仍被
  `Quote.provenance` 使用。
- 被删的部分全是孤岛代码，`__all__` 只是名字表，其余改动是注释与 docstring，没有可执行代码被
  触碰；`python -m py_compile option_pricing.py` 通过，`python option_pricing.py --selfcheck`
  普通与 `python -O` 两种方式全绿（当前 36 条），`--help` 正常。
