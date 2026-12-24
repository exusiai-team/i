"""逐位核对（AGENTS 七.1）：改框架、plugin 或策略后，所选变体 × (FULL, OOS, $1M) 的 equity / trades / events 与改前逐表相同。

  python -m scripts bitcheck --base HEAD --only IWMWG60 VS15 SOXLF QQQW    当前工作树 对 base（任意 git 引用），默认只给代表档
  python -m scripts bitcheck --base HEAD --workers 4                       不给 --only = 全部变体（要先经用户同意，AGENTS 七.1）

怎么做得快：
- 每遍回测只留三张表的摘要（schema + 行数 + polars hash_rows，blake2b），不写 parquet 再读回来比。
- 摘要按"这棵树的代码内容 + data/ 文件指纹 + polars / numpy 版本"做键，逐遍记在 scripts/_cache/bitcheck/<键>.json。
  代码和数据都没变就不重跑：本轮核对通过、提交以后，下一轮的 base 正是本轮的工作树，直接命中，只跑改后的那一棵；
  --only 只补缺的那几遍。
- 变体按策略文件分组、分给几个子进程并行（同一文件的变体共用一个 Market 和 view.cached 的选腿记忆），
  每个子进程只加载自己那组策略要的数据。
- base 树用 git archive 导出 scripts / strategy / download 到 scripts/_cache/bitcheck/tree/<commit>/，
  data/ 与分钟缓存临时联接回本树，跑完立刻拆掉联接（之后删导出目录不会碰到数据）。
- 只有出现差异时，才把有差异的变体两边各重跑一次、存完整结果到 scripts/_cache/bitcheck/diff/，并打印每张表第一处不同的行。

只比两边都有的变体；只在一边的（本轮新加的、删掉的）列出名字。子进程报错记为该遍的摘要（错误类型 + 信息），两边同样报错也算相同；
但只要有一遍报错，这一棵树的摘要缓存就不写（偶发错误，如 Windows 多进程同时写 scripts/_cache 的 PermissionError，不能当结果存下来）；
缓存先写临时文件再 os.replace，遇 PermissionError 重试几次。
本文件顶层只用标准库：子进程以脚本方式运行它，再从指定的树导入 scripts / strategy，两棵树的代码不会混。"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
IB2 = HERE.parents[1]
CACHE = IB2 / "scripts" / "_cache" / "bitcheck"
RUNS = (("FULL", "CAPITAL"), ("OOS", "CAPITAL"), ("FULL", "CAPITAL_BIG"))
TABLES = ("equity", "trades", "events")
CODE_DIRS = ("scripts", "strategy", "download")      # 影响回测结果的代码；base 树只导出这些
LINKS = ("data", "scripts/_cache/minute")             # base 树联接回本树的数据与分钟快照缓存
VERSION = 2                                          # 摘要的算法；改了就升，旧缓存自动作废（2 = hash_rows 只给 seed）


# ---- 纯函数（单测覆盖）----
def frame_digest(df) -> str:
    """一张表的摘要：schema、行数、逐行哈希（按行序）。值、行序、列名、类型任一不同，摘要就不同。"""
    h = hashlib.blake2b(digest_size=16)
    h.update(repr(list(df.schema.items())).encode())
    h.update(str(df.height).encode())
    if df.height and df.width:
        h.update(df.hash_rows(seed=0).to_numpy().tobytes())     # polars 2.0 起只有 seed 一个参数
    return h.hexdigest()


def errored(entry: dict) -> bool:
    """一遍的摘要是不是 _worker 记下的报错（"error <类型>: <信息>"）。"""
    return any(isinstance(v, str) and v.startswith("error ") for v in entry.values())


def write_json_atomic(path: Path, obj, tries: int = 5) -> bool:
    """先写同目录的临时文件再 os.replace：别的进程读到的要么是旧文件要么是完整的新文件。
    Windows 下目标正被别的进程打开时 replace 会 PermissionError：等一下重试几次；仍不行就放弃（缓存只是加速，下次重算），返回 False。"""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True), encoding="utf-8")
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return True
        except PermissionError:
            if i < tries - 1:
                time.sleep(0.1 * (i + 1))
    tmp.unlink(missing_ok=True)
    return False


def run_key(name: str, window: str, capital: str) -> str:
    return f"{name}|{window}|{capital}"


def code_files(root: Path) -> list[Path]:
    out = []
    for d in CODE_DIRS:
        for p in sorted((root / d).rglob("*.py")):
            rel = p.relative_to(root).as_posix()
            if "/_cache/" in rel or rel.startswith("scripts/tests/") or "__pycache__" in rel or rel == "scripts/bitcheck.py":
                continue
            out.append(p)
    return out + sorted((root / "scripts").glob("data_*.csv"))      # 数据剔除名单：改了名单，读到的数据就变


def code_fingerprint(root: Path) -> str:
    h = hashlib.blake2b(digest_size=16)
    for p in code_files(root):
        h.update(p.relative_to(root).as_posix().encode())
        h.update(b"\0")
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))       # 检出时的换行不同不算代码不同
        h.update(b"\0")
    return h.hexdigest()


def data_fingerprint(data: Path) -> str:
    """data/ 下全部文件按内容的指纹：parquet 记 (相对路径, 大小)（zstd 压缩后内容一变大小几乎必变），
    其它文件（.nodata、.gaps.json 等，都很小）哈希全文。数据下载、补齐后摘要作废；只改修改时间（HF 下载、同步）不作废。
    不读 parquet 的 footer：4.8 万个文件冷读要 16 s、热 4.7 s，只看大小约 1 s（#114）。"""
    h = hashlib.blake2b(digest_size=16)
    stack = [Path(os.path.realpath(data))]
    base = stack[0]
    rows = []
    while stack:
        d = stack.pop()
        with os.scandir(d) as it:
            for e in it:
                if e.is_dir(follow_symlinks=True):
                    stack.append(Path(e.path))
                    continue
                rel = Path(e.path).relative_to(base).as_posix()
                if e.name.endswith(".parquet"):
                    rows.append(f"{rel}\t{e.stat().st_size}")
                else:
                    with open(e.path, "rb") as f:
                        rows.append(f"{rel}\t{hashlib.blake2b(f.read(), digest_size=16).hexdigest()}")
    for r in sorted(rows):
        h.update(r.encode())
        h.update(b"\n")
    return h.hexdigest()


def groups(names: list[str], workers: int) -> list[list[str]]:
    """按策略文件排好，切成 workers 个大小相近的连续块：同一文件的相邻变体大多落在同一块（共用选腿记忆），
    大文件（vs15.py 有五十多个变体）也能分到几个进程上。"""
    names = sorted(names, key=lambda n: n.split(":", 1)[0])           # 稳定排序：文件内保持注册顺序
    k = max(1, min(workers, len(names)))
    q, r = divmod(len(names), k)
    out, i = [], 0
    for j in range(k):
        n = q + (j < r)
        out.append(names[i:i + n])
        i += n
    return out


def compare(a: dict, b: dict) -> tuple[list, list, list]:
    """两边的 {遍: {表: 摘要}}：返回 (不同的 (遍, 表), 只在 a 的遍, 只在 b 的遍)。"""
    diff = [(k, t) for k in sorted(a.keys() & b.keys()) for t in TABLES if a[k].get(t) != b[k].get(t)]
    return diff, sorted(a.keys() - b.keys()), sorted(b.keys() - a.keys())


# ---- 子进程：在指定的树里跑一组变体 ----
def _worker(root: str, out: str, save: str, names: list[str]) -> None:
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE.parent]
    sys.path.insert(0, root)
    os.chdir(root)
    import warnings
    warnings.filterwarnings("ignore")
    from scripts import spec
    from scripts.__main__ import load_market
    from scripts.engine.backtest import backtest
    from scripts.plugin import registry
    sts = [registry.get(n) for n in names]
    m = load_market(sts)
    res = {}
    for n, st in zip(names, sts):
        for w, cap in RUNS:
            k = run_key(n, w, cap)
            try:
                r = backtest(st, m, getattr(spec, cap), w)
            except Exception as e:                          # noqa: BLE001  两边同样报错也算相同
                res[k] = dict.fromkeys(TABLES, f"error {type(e).__name__}: {e}")
                continue
            res[k] = {t: frame_digest(getattr(r, t)) for t in TABLES}
            if save:
                r.save(Path(save) / k.replace("|", "_").replace(":", "_"))
    Path(out).write_text(json.dumps(res), encoding="utf-8")


def _names(root: str, out: str) -> None:
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != HERE.parent]
    sys.path.insert(0, root)
    from scripts.plugin import registry
    Path(out).write_text(json.dumps(registry.names()), encoding="utf-8")


def _spawn(*args) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-B", str(HERE), *args], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)


def _wait(p: subprocess.Popen, what: str) -> None:
    _, err = p.communicate()
    if p.returncode:
        raise RuntimeError(f"{what} failed:\n{err[-3000:]}")


# ---- 主流程 ----
def tree_names(root: Path) -> list[str]:
    out = CACHE / f"names_{os.getpid()}.json"
    _wait(_spawn("_names", str(root), str(out)), f"list variants in {root}")
    names = json.loads(out.read_text(encoding="utf-8"))
    out.unlink()
    return names


def digests(root: Path, names: list[str], workers: int, data_fp: str, save: Path | None = None) -> dict:
    """root 这棵树里 names 的全部遍的摘要；按键缓存，只跑缺的。save 给了就不用缓存、全部重跑并存完整结果。"""
    import numpy
    import polars
    key = hashlib.blake2b(f"{VERSION}|{code_fingerprint(root)}|{data_fp}|{polars.__version__}|{numpy.__version__}".encode(),
                          digest_size=12).hexdigest()
    path = CACHE / f"{key}.json"
    have = {}
    if save is None and path.exists():
        try:
            have = json.loads(path.read_text(encoding="utf-8"))
        except (PermissionError, json.JSONDecodeError):     # 别的进程正在换这个文件：当没有缓存，重跑
            have = {}
    have = {k: v for k, v in have.items() if not errored(v)}    # 旧版本存下的报错摘要不当结果，重跑
    todo = [n for n in names if any(run_key(n, w, c) not in have for w, c in RUNS)]
    if todo:
        t0 = time.perf_counter()
        procs = []
        for i, g in enumerate(groups(todo, workers)):
            out = CACHE / f"part_{os.getpid()}_{i}.json"
            procs.append((_spawn("_worker", str(root), str(out), str(save or ""), *g), out, g))
        for p, out, g in procs:
            _wait(p, f"backtests {g[0]}… in {root}")
            have.update(json.loads(out.read_text(encoding="utf-8")))
            out.unlink()
        failed = sorted(k for k, v in have.items() if errored(v))
        if failed:                                      # 报错的遍只用于这一次的比较，不进缓存：下次重跑，不会把偶发错误当结果
            print(f"  {root}: {len(failed)} runs errored, not cached: {', '.join(failed[:5])}{'…' if len(failed) > 5 else ''}")
        elif save is None:
            write_json_atomic(path, have)
        print(f"  {root}: ran {len(todo)} variants × {len(RUNS)} in {time.perf_counter() - t0:.0f}s ({len(procs)} processes)")
    else:
        print(f"  {root}: cached ({path.name})")
    return {run_key(n, w, c): have[run_key(n, w, c)] for n in names for w, c in RUNS}


def _link(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def export(ref: str) -> tuple[Path, str]:
    """把 ref 的 scripts / strategy / download 导出到 scripts/_cache/bitcheck/tree/<commit>/IB2。"""
    sha = subprocess.run(["git", "-C", str(IB2), "rev-parse", f"{ref}^{{commit}}"], capture_output=True, text=True, check=True).stdout.strip()
    root = CACHE / "tree" / sha / "IB2"
    if not (root / "scripts" / "__main__.py").exists():
        tar = subprocess.run(["git", "-C", str(IB2), "archive", "--format=tar", sha, *CODE_DIRS], capture_output=True, check=True).stdout
        root.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            t.extractall(root, filter="data")
    return root, sha


def check(base: str, workers: int = 4, only: list[str] | None = None, explain: bool = True) -> bool:
    CACHE.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    broot, sha = export(base)
    links = [broot / x for x in LINKS]
    try:
        for x, link in zip(LINKS, links):
            if not os.path.lexists(link):
                (IB2 / x).mkdir(parents=True, exist_ok=True)
                _link(Path(os.path.realpath(IB2 / x)), link)
        data_fp = data_fingerprint(IB2 / "data")
        new_names, base_names = tree_names(IB2), tree_names(broot)
        common = [n for n in new_names if n in set(base_names)]
        if only:
            common = [n for n in common if n in only or n.split(":", 1)[-1] in only]
        print(f"bitcheck: working tree vs {base} ({sha[:9]}): {len(common)} variants")
        a = digests(broot, common, workers, data_fp)
        b = digests(IB2, common, workers, data_fp)
        diff, _, _ = compare(a, b)
        only_new = sorted(set(new_names) - set(base_names))
        only_base = sorted(set(base_names) - set(new_names))
        if only_new:
            print(f"  only in working tree (not compared): {', '.join(only_new)}")
        if only_base:
            print(f"  only in {base}: {', '.join(only_base)}")
        n = len(a) * len(TABLES)
        if not diff:
            print(f"{n} tables equal  ({time.perf_counter() - t0:.0f}s)")
            return True
        print(f"DIFF in {len(diff)} of {n} tables:")
        for k, t in diff:
            print(f"  {k}  {t}")
        if explain:
            _explain(broot, sorted({k.split("|")[0] for k, _ in diff}), workers, data_fp)
        return False
    finally:
        for link in links:
            if os.path.lexists(link):
                os.rmdir(link) if os.name == "nt" else os.unlink(link)      # 只拆联接，不碰目标


def _explain(broot: Path, names: list[str], workers: int, data_fp: str) -> None:
    import shutil

    import polars as pl
    out = CACHE / "diff"
    shutil.rmtree(out, ignore_errors=True)                  # 只有本次重跑的结果（目录里没有联接）
    for side, root in (("base", broot), ("new", IB2)):
        digests(root, names, workers, data_fp, save=out / side)
    for d in sorted(p.name for p in (out / "base").iterdir()):
        for t in TABLES:
            x, y = pl.read_parquet(out / "base" / d / f"{t}.parquet"), pl.read_parquet(out / "new" / d / f"{t}.parquet")
            if x.equals(y):
                continue
            print(f"  {d}/{t}: base {x.shape} vs new {y.shape}")
            if x.schema != y.schema:
                print(f"    schema: {dict(x.schema)} vs {dict(y.schema)}")
                continue
            m = min(x.height, y.height)
            bad = (x.head(m).with_row_index() .join(y.head(m).with_row_index(), on="index", suffix="_new")
                   .filter(pl.any_horizontal(pl.col(c).ne_missing(pl.col(f"{c}_new")) for c in x.columns)))
            if not bad.height:
                print(f"    first {m} rows equal; one side has extra rows")
                continue
            row = bad.row(0, named=True)
            keys = {c: row[c] for c in ("date", "id", "tag", "at", "kind") if c in x.columns}
            cols = {c: (row[c], row[f"{c}_new"]) for c in x.columns if row[c] != row[f"{c}_new"]}
            print(f"    first differing row {row['index']} {keys}: (base, new) {cols}")
    print(f"  full results: {out}")


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m scripts bitcheck", description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", required=True, help="改前的 git 引用（commit、分支等）")
    ap.add_argument("--workers", type=int, default=4, help="并行子进程数（每个约 1.5–2.5 GB）")
    ap.add_argument("--only", nargs="*", help="只核对这些变体（变体名或 文件名:变体）")
    ap.add_argument("--no-explain", action="store_true", help="有差异时不重跑落盘")
    a = ap.parse_args(argv)
    return 0 if check(a.base, a.workers, a.only, not a.no_explain) else 1


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:] or [""]
    if cmd == "_worker":
        _worker(rest[0], rest[1], rest[2], rest[3:])
    elif cmd == "_names":
        _names(rest[0], rest[1])
    else:
        sys.exit(main(sys.argv[1:]))
