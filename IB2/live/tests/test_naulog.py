"""Nautilus 日志改写（broker/naulog.py）：样本取自 2026-10-31 paper 网关实测的原文。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from live.broker.naulog import Tail, compact, parse  # noqa: E402

Q = ('2026-10-31T06:10:21.991031101Z [ERROR] DRILL-LIVE-001.nautilus_interactive_brokers::data::core: '
     'Quote subscription error for {}=CRYPTO.PAXOS: Subscription error: Notice(Notice {{ request_id: Some(1500000004), '
     'code: 10197, message: "同时存在多个真实账户交易会话时无法获得市场数据", error_time: Some(2026-10-31 6:10:51.428 +00:00:00), '
     'advanced_order_reject_json: "" }})')
CLIENT = "2026-10-31T05:57:48.598634900Z [ERROR] DRILL-LIVE-001.ibapi::messages: [326] 客户号码已被使用，无法连接。请用未被使用的客户号码重试。"
PLAIN = ("2026-10-31T05:57:49.118034900Z [ERROR] DRILL-LIVE-001.nautilus_data::engine: "
         "Failed to connect data client IB: connection failed")


def test_parse_known_code_and_symbol():
    kind, key, text, sym = parse(Q.format("BTC.USD"))
    assert (kind, key, sym) == ("error", "error:10197", "BTC.USD")
    assert text.startswith("10197 真账户在别处登录")
    assert parse(CLIENT)[2].startswith("326 client_id 被占用")
    assert parse(PLAIN)[2] == "engine: Failed to connect data client IB: connection failed"
    assert parse("  continuation line") is None


def test_compact_merges_symbols():
    out = compact([Q.format(s) for s in ("BTC.USD", "LTC.USD", "ETH.USD", "BTC.USD")] + [PLAIN])
    assert len(out) == 2
    assert out[0][2].endswith("（BTC.USD LTC.USD ETH.USD）")
    assert out[1][0] == "error" and "connection failed" in out[1][2]


def test_paper_warns():
    """paper / live 看 warn：两处转述的同一个 2100 合成一条，行情农场按代码合并、农场名进括号。"""
    w = "2026-10-31T06:25:58.352470600Z [WARN] DRILL-LIVE-001."
    out = compact([w + "ibapi::messages: [2100] API客户端已退订账户数据。",
                   w + "nautilus_interactive_brokers::execution::updates: Received IB order notice: [2100] API客户端已退订账户数据。",
                   w + "nautilus_interactive_brokers::execution::updates: Received IB order notice: [2104] 市场数据场连接正常:usopt",
                   w + "nautilus_interactive_brokers::execution::updates: Received IB order notice: [2104] 市场数据场连接正常:uscrypto",
                   w + "nautilus_common::cache: Residual Position(LONG 2_000 TLT=STK.NASDAQ, id=TLT=STK.NASDAQ-EXTERNAL)"])
    assert [x[2] for x in out] == ["2100 另一个客户端接管了账户推送（无害）", "2104 行情农场已连接（usopt uscrypto）",
                                   "cache: Residual Position(LONG 2_000 TLT=STK.NASDAQ, id=TLT=STK.NASDAQ-EXTERNAL)"]
    assert {x[0] for x in out} == {"warn"}


def test_tail_prints_once_per_repeat(tmp_path, capsys):
    p = tmp_path / "n.log"
    p.write_text("old line from an earlier run\n", encoding="utf-8")
    t = Tail(p, show=("error",))                                   # 从启动时的末尾读：旧内容不打
    with open(p, "a", encoding="utf-8") as f:
        f.write(Q.format("BTC.USD") + "\n" + Q.format("ETH.USD") + "\n")
    t._drain()
    with open(p, "a", encoding="utf-8") as f:
        f.write(Q.format("LTC.USD") + "\n" + PLAIN.replace("[ERROR]", "[WARN]") + "\n")
    t._drain()                                                     # 10197 60 秒内不重打；warn 不在 show 里
    out = [x for x in capsys.readouterr().out.splitlines() if x.strip()]
    assert len(out) == 1 and "10197" in out[0] and out[0].endswith("（BTC.USD ETH.USD）")
    assert out[0].split()[1:3] == ["-", "error"]
