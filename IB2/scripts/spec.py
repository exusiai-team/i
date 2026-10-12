"""口径常量的唯一定义处（IB2/AGENTS.md 四、五）。框架与评估只从这里取，不手写日期和费用；
开平仓时点、门槛、定仓等策略细则不放这里，归各策略插件。"""
from datetime import date, time

# 窗口：IS 选参，OOS 固定的样本外，全段 = 两段相连。
S0 = date(2020, 12, 1)
IS_END = date(2025, 9, 24)
OOS = (date(2025, 9, 25), date(2026, 9, 23))
DATA_END = OOS[1]
WINDOWS = {"IS": (S0, IS_END), "OOS": OOS, "FULL": (S0, DATA_END)}

# 向前滚动：每折 (训练段, 检验段)，检验段首尾相接铺满 IS 尾部（原 u_long_select.FOLDS 的 F1–F3）。
FOLDS = {"F1": ((S0, date(2022, 9, 30)), (date(2022, 10, 1), date(2023, 9, 30))),
         "F2": ((S0, date(2023, 9, 30)), (date(2023, 10, 1), date(2024, 9, 30))),
         "F3": ((S0, date(2024, 9, 30)), (date(2024, 10, 1), IS_END))}

# 账户
CAPITAL = 25_000
CAPITAL_BIG = 1_000_000
MAX_INPLAY = 1.0            # 在场最大亏损合计 ≤ MAX_INPLAY × 权益（相当于保证金约束）

# 费用与合约（IBKR）
MULTIPLIER = 100
FEE_PER_CONTRACT = 0.65     # 每张每腿每次成交
PRICE_TICK = 0.01
EXERCISE_FEE = 0.0          # 到期行权 / 被行权
# 到期一律按内在价值现金交割（用户 2026-10-10：接近 IBKR、不做实物交割与行权后的股票）；结算价 = 标的到期日收盘价

# 时刻（美东）：EOD 盘口按收盘时刻可见
MARKET_CLOSE = time(16, 0)

# 指标约定
ANN_DAYS = 252
YEAR_DAYS = 365.25

# 评估：同跌情景 (IWM 跌幅, SPY 跌幅)、分块自助抽样
STRESS_DROPS = ((0.03, 0.03), (0.047, 0.047), (0.08, 0.08), (0.12, 0.12))
BOOT_N = 5000
BOOT_BLOCK = 4
SEED = 0
