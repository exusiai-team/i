"""文档与代码同步：README / PERFORMANCE / 各文件文档串里写的每条 `python -m live.main …` 命令都能被入口解析，
提到的 live.xxx 模块与 live/xxx 文件都还在（改名、删文件、加参数后忘改文档，这里跑红）。"""
import re
import shlex
import sys
from pathlib import Path

import pytest

LIVE = Path(__file__).resolve().parents[1]
IB2 = LIVE.parent
sys.path.insert(0, str(IB2))

from live.main import parse  # noqa: E402

DOCS = sorted({*LIVE.glob("*.md"), *LIVE.rglob("*.py"), IB2 / "AGENTS.md"} - {Path(__file__).resolve()})
CMD = re.compile(r"python -m live\.main(\S*)([^#\n`|]*)")
MOD = re.compile(r"(?<![\w/.])live(?:\.[a-z_]\w*)+")
FILE = re.compile(r"(?<![\w.])live/[\w/]+\.(?:py|md)")


def _hits(rx):
    return [(p.relative_to(IB2), m) for p in DOCS for m in rx.finditer(p.read_text(encoding="utf-8"))]


def _commands():
    """去掉写法模板（带 <名字>、[--x] 占位的）。"""
    return [(w, m) for w, m in _hits(CMD) if not re.search(r"[<\[]", m.group(2))]


@pytest.mark.parametrize("where,m", _commands(), ids=lambda x: str(x) if isinstance(x, Path) else x.group(0).strip()[:60])
def test_documented_commands_parse(where, m):
    assert m.group(1) == "", f"{where}: `live.main` 后面粘了字符：{m.group(0)!r}"
    argv = [x for x in shlex.split(m.group(2)) if x != "\\"]
    try:
        parse(argv)
    except SystemExit as e:
        if e.code == 0:                         # --help
            return
        pytest.fail(f"{where}: 文档里的命令解析不了：{m.group(0).strip()!r}（exit {e.code}）")


def _resolves(dotted: str) -> bool:
    """live.a.b.c：去掉末尾若干段（可能是函数名）后能落到 live/ 下的模块或包，且不只剩 live 本身。"""
    parts = dotted.split(".")
    if all(len(x) == 1 for x in parts[1:]):     # live.x 这类举例占位
        return True
    for n in range(len(parts), 1, -1):
        p = IB2.joinpath(*parts[:n])
        if p.with_suffix(".py").exists() or (p / "__init__.py").exists():
            return True
    return False


def test_module_references_exist():
    bad = sorted({f"{w}: {m.group(0)}" for w, m in _hits(MOD) if not _resolves(m.group(0))})
    assert not bad, bad


def test_file_references_exist():
    bad = sorted({f"{w}: {m.group(0)}" for w, m in _hits(FILE)
                  if not (IB2 / m.group(0)).exists() and not m.group(0).startswith("live/runs/")})
    assert not bad, bad
