"""分层守门：按 import 语句检查各层只依赖允许的层，插件之间不互相 import，策略侧不碰 Nautilus / IB。"""
import ast
from pathlib import Path

LIVE = Path(__file__).resolve().parents[1]
BROKER_LIBS = ("nautilus_trader", "ibapi", "ib_async")
# 层 → 允许 import 的 live 内模块前缀（自己这层总是允许）
ALLOWED = {
    "core": (),
    "signal": (),
    "strategies": ("live.core", "live.signal", "live.journal", "live.console", "live.strategies.common"),
    "broker": ("live.core", "live.journal", "live.console"),
}


def imports(p: Path) -> set[str]:
    out = set()
    for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            # from live import journal → live.journal；from live.x import y → live.x
            out |= {f"{n.module}.{a.name}" for a in n.names} if n.module == "live" else {n.module}
    return out


def test_layers():
    bad = []
    for layer, allowed in ALLOWED.items():
        for p in (LIVE / layer).glob("*.py"):
            me = f"live.{layer}.{p.stem}"
            for m in imports(p):
                if layer != "broker" and m.startswith(BROKER_LIBS):
                    bad.append((me, m))
                elif m.startswith("live") and m != me and not m.startswith(f"live.{layer}") | m.startswith(allowed):
                    bad.append((me, m))
                elif layer == "strategies" and m.startswith("live.strategies.") and m != "live.strategies.common":
                    bad.append((me, m))                      # 插件之间不互相 import
    assert not bad, bad
