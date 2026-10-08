"""G02：路径面板重放必须复现 A/B（f18_report：A 103.8% / −12.1%，B 205.6% / −22.0%；对手价 96.8% / −12.3%、193.6% / −27.6%）。"""
from g_lib import fmt, report, tier

for slip in (0.5, 1.0):
    for name in ("A", "B"):
        eq, done = tier(name, slip=slip)
        print(f"slip {slip} {name}: {fmt(report(eq))}  成交 {len(done)}")
