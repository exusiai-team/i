"""把 bucket 里 zstd 3 的盘中月文件并行重压成 zstd 19（issue #10 云端队列的配套；2026-12-01 用户定）。
python -B IB2/sellput/explore/theta_standard/recompress.py [--shard I --shards N] [--budget-min 300] [--procs 2]

云端队列在 4 核 runner 上把盘中月文件写成 zstd 3（zstd 19 慢约 24 倍，会吃满 CPU 拖住下载），核对上传后把
「相对数据根路径 \\t 远端 xet_hash」登记到 bucket 的 _meta/zstd3/（只增）。本脚本：
- 待办 = 登记里「远端当前 xet_hash 仍等于登记值」的文件；重压覆盖后哈希变了，自然出列，不用另记完成清单。
- 两阶段登记：云端同步前先登记意向（哈希留空），核对后再登记哈希。只有意向、远端已有的文件（取消卡在两步之间）
  由 adopt 补登记远端当前哈希，再照常重压。parquet 文件尾只记压缩算法、不记级别，不能靠读文件尾找漏登记的。
- 按路径哈希分给 N 个分片（workflow 的 matrix 并行跑）；每个文件：下载 → 读 → 写 zstd 19 → 读回逐值比较 →
  上传前再查一次远端哈希没变 → 覆盖上传 → 核对远端大小。任何一步不对就跳过这个文件（下一轮再试），不覆盖。
- 不占 ThetaData 会话，可与下载队列同时跑；只碰盘中月文件（写一次不再改），不碰 EOD / OI（会反复并成年文件）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cloud as C  # noqa: E402
import polars as pl  # noqa: E402
from polars.testing import assert_frame_equal  # noqa: E402

R = C.R
WORK = R.IB2 / 'temp' / 'recompress'


def registered() -> tuple[dict[str, str], set[str]]:
    """拉回 _meta/zstd3 下全部登记（小文件，一次 sync）。返回 (路径 → 登记时的 xet_hash（后登记的覆盖先登记的），
    只登记过意向（哈希留空）的路径)。意向是 cloud.upload_pass 同步前写的，见 adopt。"""
    meta = WORK / 'meta'
    meta.mkdir(parents=True, exist_ok=True)
    try:
        R.hf(['uvx', 'hf', 'buckets', 'sync', f'hf://buckets/{R.BUCKET}/{C.META}', str(meta)])
    except RuntimeError as e:
        if 'not found' in str(e).lower() or '404' in str(e):
            return {}, set()
        raise
    out, intents = {}, set()
    for f in sorted(meta.glob('*.tsv')):
        for line in f.read_text(encoding='utf-8').splitlines():
            rel, _, h = line.partition('\t')
            if rel and h:
                out[rel] = h
            elif rel:
                intents.add(rel)
    return out, intents - set(out)


def _mine(rel: str, shard: int, shards: int) -> bool:
    return int(hashlib.md5(rel.encode()).hexdigest(), 16) % shards == shard


def adopt(intents: set[str], reg: dict[str, str], shard: int, shards: int) -> dict[str, str]:
    """只有意向、远端却已有文件的路径（云端在「已上传、未登记哈希」之间被取消）：把远端当前哈希补登记进 META，
    之后照常重压、哈希一变自然出列。须先 remote_index 填好 C.HASHES。补登记失败就本轮不碰这些文件。"""
    found = {k: C.HASHES[k] for k in sorted(intents) if k not in reg and C.HASHES.get(k) and _mine(k, shard, shards)}
    if not found:
        return {}
    tmp = WORK / f'adopt-{shard}.tsv'
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(''.join(f'{k}\t{h}\n' for k, h in found.items()), encoding='utf-8')
    try:
        R.hf(['uvx', 'hf', 'buckets', 'cp', str(tmp),
              f'hf://buckets/{R.BUCKET}/{C.META}/recompress-adopt-{shard}-{time.time_ns()}.tsv'])
    except RuntimeError as e:
        print(f'WARN 补登记 {len(found)} 个只有意向的文件失败（本轮不碰）：{str(e)[-200:]}', flush=True)
        return {}
    print(f'补登记 {len(found)} 个只有意向、远端已有的文件（上传后、登记哈希前被取消）', flush=True)
    return found


def pending(reg: dict[str, str], shard: int, shards: int, intents: set[str] = frozenset()) -> list[tuple[str, str]]:
    """远端当前哈希仍等于登记值、且落在本分片的文件；只有意向、远端已有的文件先补登记（adopt）再算进来。"""
    C.HASHES.clear()
    C.remote_index({k.split('/', 1)[0] for k in (*reg, *intents)})
    reg = {**reg, **adopt(set(intents), reg, shard, shards)}
    return [(k, h) for k, h in sorted(reg.items()) if C.HASHES.get(k) == h and _mine(k, shard, shards)]


def remote_entry(rel: str) -> tuple[int | None, str | None]:
    folder = rel.rsplit('/', 1)[0]
    C.HASHES.pop(rel, None)
    sizes = C.remote_index({folder})          # remote_index 按前缀列，目录也是前缀
    return sizes.get(rel), C.HASHES.get(rel)


def rewrite(src: Path, dst: Path) -> int:
    """src 流式重写成 zstd 19 的 dst（polars sink：多线程压缩、内存有上限），再按 src 的行组分段读回、精确比较。返回行数。
    旧写法整表读入、写出、再整表读回比较，内存随文件线性涨（本机实测 1000 万行 1.9 GB、3000 万行 5.3 GB），SPXW Greeks
    这类五千万行的月文件两个进程就把 16 GB runner 撑爆、runner 被系统杀掉（2026-12-01 run 46612714351 的分片 0、3）。
    流式写同样 3000 万行峰值 1.0 GB、耗时相同；pyarrow 逐行组写省内存但单线程压缩慢 11 倍，不用。"""
    import pyarrow.parquet as pq
    pl.scan_parquet(src).sink_parquet(dst, compression='zstd', compression_level=19, maintain_order=True)
    if pl.read_parquet_schema(dst) != pl.read_parquet_schema(src):
        raise ValueError(f'schema 变了：{pl.read_parquet_schema(src)} → {pl.read_parquet_schema(dst)}')
    pf, rows = pq.ParquetFile(src), 0
    for i in range(pf.num_row_groups):
        a = pl.from_arrow(pf.read_row_group(i))
        assert_frame_equal(pl.scan_parquet(dst).slice(rows, a.height).collect(), a, check_exact=True)
        rows += a.height
    total = pl.scan_parquet(dst).select(pl.len()).collect().item()
    if total != rows:
        raise ValueError(f'行数不一致：{rows} → {total}')
    return rows


def one(rel: str, expect: str) -> str:
    """重压一个文件；返回一行结果。异常折成「跳过」，不覆盖远端。"""
    src = WORK / 'f' / rel
    dst = src.with_name(src.stem + '.z19.parquet')
    src.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:
        R.hf(['uvx', 'hf', 'buckets', 'cp', f'hf://buckets/{R.BUCKET}/{R.REMOTE}/{rel}', str(src)])
        rows = rewrite(src, dst)
        size, h = remote_entry(rel)
        if h != expect:
            return f'跳过 {rel}：远端哈希已变（{expect[:8]} → {str(h)[:8]}），不覆盖'
        R.hf(['uvx', 'hf', 'buckets', 'cp', str(dst), f'hf://buckets/{R.BUCKET}/{R.REMOTE}/{rel}'])
        size, h = remote_entry(rel)
        if size != dst.stat().st_size:
            return f'跳过 {rel}：上传后远端大小 {size} ≠ 本地 {dst.stat().st_size}（下一轮再试）'
        return (f'ok {rel} {rows / 1e6:.1f}M行 {src.stat().st_size / 1e6:.0f}→{dst.stat().st_size / 1e6:.0f} MB '
                f'{time.time() - t0:.0f}s')
    except Exception as e:  # noqa: BLE001  单个文件失败不停整轮
        return f'跳过 {rel}：{type(e).__name__} {str(e)[-200:]}'
    finally:
        src.unlink(missing_ok=True)
        dst.unlink(missing_ok=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--shard', type=int, default=0)
    ap.add_argument('--shards', type=int, default=1)
    ap.add_argument('--budget-min', type=float, default=300, help='到点不再派新文件')
    ap.add_argument('--procs', type=int, default=2, help='同时重压的文件数（一个 trade-quote 月文件读进来要几 GB 内存）')
    a = ap.parse_args(argv)
    t0 = time.time()
    reg, intents = registered()
    todo = pending(reg, a.shard, a.shards, intents)
    print(f'登记 {len(reg)} 个（另有只登记意向 {len(intents)} 个），本分片 {a.shard}/{a.shards} 待重压 {len(todo)} 个', flush=True)
    done = skipped = 0
    with ProcessPoolExecutor(a.procs) as ex:
        futs, it = set(), iter(todo)
        while True:
            while len(futs) < a.procs and time.time() - t0 < a.budget_min * 60:
                nxt = next(it, None)
                if nxt is None:
                    break
                futs.add(ex.submit(one, *nxt))
            if not futs:
                break
            fut = next(as_completed(futs))
            futs.discard(fut)
            line = fut.result()
            done, skipped = done + line.startswith('ok'), skipped + (not line.startswith('ok'))
            print(f'[{done + skipped}/{len(todo)}] {line}', flush=True)
    shutil.rmtree(WORK / 'f', ignore_errors=True)
    msg = f'重压分片 {a.shard}/{a.shards}：完成 {done}，跳过 {skipped}，剩 {len(todo) - done - skipped}，用时 {C.hms(time.time() - t0)}'
    print(msg, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(msg + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
