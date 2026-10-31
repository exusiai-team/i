"""周末演练（只许 dry）：用 IB 的 PAXOS 加密货币（7×24）在同一个执行端上同时跑几种情况，检验插件约定够不够用、执行端各条路径对不对。
每个情况是一个独立的小插件；Drill 把它们组合成一个插件（Job 名前缀区分、chain / decide 按 Job 分派），执行端完全不知道有几个策略。

| 情况 | 走的路径 | 期望 |
|---|---|---|
| single  | 单腿：买 BTC | 挂单期逐秒出价 |
| pick    | watch BTC 现价 → chain 按现价要 ETH / LTC / BCH → decide 在快照里挑最贵与最便宜的两条做价差（像按现价选行权价） | 出价；没挑中的那条退订 |
| stagger | 两张价差单错开出、挂单期重叠 | 两张都出价，各自期满 |
| skip    | decide 不开（返回 None） | 记 skip，不出价 |
| late    | 开仓时刻已过 | 执行端跳过：entry time passed |
| nochain | chain 一直缺输入 | 到开仓时刻记 error，立即跳过 |
| bogus   | 要一个不存在的合约 | 一个都没加载到，立即跳过 |

    uv run python -m live.main --strategy drill                        # 全部情况，跑完逐条对流水判 PASS / FAIL，任一 FAIL 退出码 1
    uv run python -m live.main --strategy drill --cases pick stagger   # 只跑某几种"""
from __future__ import annotations

from datetime import timedelta

from live import console, journal
from live.core.plugin import Contract, Job, Plugin
from live.strategies.common import ramp_order

BTC, ETH, LTC, BCH = (Contract("CRYPTO", s, "PAXOS") for s in ("BTC", "ETH", "LTC", "BCH"))
BOGUS = Contract("CRYPTO", "NOPE", "PAXOS")
S = timedelta(seconds=1)


class Case(Plugin):
    """一个情况：给出相对启动时刻的出单 / 期满秒数。"""
    modes = ("dry",)
    at, till = 4, 20

    def jobs(self, now, mode):
        return [Job(self.name, now + self.at * S, now + self.till * S, prefetch=now)]


class Single(Case):
    name = "single"

    def chain(self, job, quote):
        return [BTC]

    def decide(self, job, quotes, positions):
        return ramp_order([(BTC, +1)], head="买 BTC（单腿）")


class Pick(Case):
    name, at, till = "pick", 6, 24

    def watch(self):
        return [BTC]

    def chain(self, job, quote):
        q = quote(BTC)
        if q is None or not q[0] > 0:
            return None                                     # 现价没到：执行端每秒再问
        job.ctx["btc"] = (q[0] + q[1]) / 2
        return [ETH, LTC, BCH]

    def decide(self, job, quotes, positions):
        mid = {c: (b + a) / 2 for c, (b, a) in quotes.items() if b > 0 and a > 0}
        if len(mid) < 2:
            journal.record("skip", job=job.name, why="fewer than 2 quoted", quoted=len(mid))
            return None
        hi, lo = max(mid, key=mid.get), min(mid, key=mid.get)
        journal.record("pick", job=job.name, btc=job.ctx["btc"], short=hi.symbol, long=lo.symbol, mids={c.symbol: m for c, m in mid.items()})
        return ramp_order([(hi, -1), (lo, +1)], head=f"BTC {job.ctx['btc']:.2f} 时挑出 卖 {hi.symbol} / 买 {lo.symbol}")


class Stagger(Case):
    name = "stagger"

    def jobs(self, now, mode):
        return [Job("stagger-a", now + 5 * S, now + 18 * S, prefetch=now),
                Job("stagger-b", now + 12 * S, now + 28 * S, prefetch=now)]

    def chain(self, job, quote):
        return [ETH, LTC]

    def decide(self, job, quotes, positions):
        return ramp_order([(ETH, -1), (LTC, +3)], head="卖 ETH / 买 3 LTC")


class Skip(Case):
    name, at = "skip", 4

    def chain(self, job, quote):
        return [ETH]

    def decide(self, job, quotes, positions):
        journal.record("skip", job=job.name, why="drill: decide says no")
        return None


class Late(Case):
    name, at = "late", -60

    def chain(self, job, quote):
        return [ETH]

    def decide(self, job, quotes, positions):
        raise AssertionError("late 不该走到 decide")


class NoChain(Case):
    name, at = "nochain", 4

    def chain(self, job, quote):
        return None

    def decide(self, job, quotes, positions):
        raise AssertionError("nochain 不该走到 decide")


class Bogus(Case):
    name, at = "bogus", 6

    def chain(self, job, quote):
        return [BOGUS]

    def decide(self, job, quotes, positions):
        raise AssertionError("bogus 不该走到 decide")


def _brief(r: dict) -> str:
    """结果表 OUTCOME 里一条流水的缩写（0 也要显示）。"""
    if r["kind"] == "pick":
        return f"sell {r['short']}"
    if r["kind"] == "dry":
        return f"dry {r['priced']} priced"
    return str(r.get("why") or r["kind"])


CASES = {c.name: c for c in (Single, Pick, Stagger, Skip, Late, NoChain, Bogus)}
# 期望（Drill.finish 对流水判）：job → 必须出现的 (kind, why 片段)；"dry" = 挂单期至少有一行有价
EXPECT = {
    "single": [("dry", "")], "pick": [("pick", ""), ("dry", "")],
    "stagger-a": [("dry", "")], "stagger-b": [("dry", "")],
    "skip": [("skip", "decide says no")], "late": [("skip", "entry time passed")],
    "nochain": [("error", "chain inputs not ready"), ("skip", "no contracts loaded")],
    "bogus": [("chain", ""), ("skip", "no contracts loaded")],
}


class Drill(Plugin):
    name = "drill"
    modes = ("dry",)

    @staticmethod
    def add_args(ap):
        ap.add_argument("--cases", nargs="+", default=list(CASES), choices=list(CASES))

    @classmethod
    def from_args(cls, a):
        return cls(a.cases)

    def __init__(self, cases=tuple(CASES)):
        self.cases = [CASES[c]() for c in cases]
        self.owner: dict[str, Plugin] = {}

    def watch(self):
        return list({c.key: c for p in self.cases for c in p.watch()}.values())

    def jobs(self, now, mode):
        self.t0 = now - S
        out = []
        for p in self.cases:
            for j in p.jobs(now, mode):
                self.owner[j.name] = p
                out.append(j)
        return out

    def chain(self, job, quote):
        return self.owner[job.name].chain(job, quote)

    def decide(self, job, quotes, positions):
        return self.owner[job.name].decide(job, quotes, positions)

    def finish(self) -> int:
        """对这次运行的流水逐个 Job 判 PASS / FAIL；任一 FAIL 返回 1。"""
        all_rows = journal.rows_since(self.t0)
        ok_all, out = True, []
        for job in (j for j in EXPECT if j in self.owner):
            mine = [r for r in all_rows if r.get("job") == job]
            miss = [(k, w) for k, w in EXPECT[job] if not any(
                r["kind"] == k and w in str(r.get("why", "")) and (k != "dry" or r.get("priced", 0) > 0) for r in mine)]
            ok_all &= not miss
            chain = next((f"n={r['n']}" for r in mine if r["kind"] == "chain"), "-")
            seen = ", ".join(_brief(r) for r in mine if r["kind"] not in ("wait", "chain"))
            out.append(["PASS" if not miss else "FAIL", job, chain, seen + (f"; missing {miss}" if miss else "")])
        console.console.print()
        console.console.print(console.table(["RESULT", "JOB", "CHAIN", "OUTCOME"], out))
        return 0 if ok_all else 1
