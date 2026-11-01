"""--doctor 的离线部分：时区别名的写法（2026-10-30 中文 / 英文网关各踩过一次）。"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from live.broker import doctor, node  # noqa: E402,F401  import node = 登记别名


def test_alias_covers_both_gateway_languages():
    al = doctor.tz_aliases()
    assert al["台北标准时间"] == al["Taiwan Standard Time"] == "Asia/Taipei"


def test_alias_separator_is_semicolon():
    """逗号 ibapi 不认：整串会被当成一个名字。"""
    assert "," not in os.environ["IBAPI_TIMEZONE_ALIASES"]
    assert doctor.tz_aliases("a=X;b=Y") == {"a": "X", "b": "Y"}
