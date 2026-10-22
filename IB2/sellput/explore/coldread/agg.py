"""pyinstrument -r json 的按函数汇总：inclusive（同一栈里只算一次）与 self 时间，前 N 名。
用法：python -B agg.py prof.json [N] [过滤子串]"""
import json
import sys
from collections import defaultdict


def main():
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    pat = sys.argv[3] if len(sys.argv) > 3 else ""
    inc, slf = defaultdict(float), defaultdict(float)
    root = data["root_frame"]

    def rec(node, stack):
        key = f"{node['function']}  {node['file_path_short']}:{node['line_no']}"
        first = key not in stack
        if first:
            inc[key] += node["time"]
            stack.add(key)
        slf[key] += node["time"] - sum(c["time"] for c in node.get("children", []))
        for c in node.get("children", []):
            rec(c, stack)
        if first:
            stack.discard(key)

    rec(root, set())
    print(f"total {root['time']:.2f}s")
    print("--- inclusive")
    for k, v in sorted(inc.items(), key=lambda kv: -kv[1])[:n]:
        if pat in k:
            print(f"{v:8.2f}  {slf[k]:7.2f}  {k}")
    print("--- self")
    for k, v in sorted(slf.items(), key=lambda kv: -kv[1])[:n]:
        if pat in k:
            print(f"{v:8.2f}  {k}")


if __name__ == "__main__":
    main()
