"""把 bucket 里 zstd 3 的盘中月文件并行重压成 zstd 19（issue #10 云端队列的配套；2026-12-01 用户定）。
python -B IB2/sellput/explore/theta_standard/recompress.py [--shard I --shards N] [--budget-min 300] [--procs 2]

云端队列在 4 核 runner 上把盘中月文件写成 zstd 3（zstd 19 慢约 24 倍，会吃满 CPU 拖住下载），核对上传后把
「相对数据根路径 \\t 远端 xet_hash」登记到 bucket 的 _meta/zstd3/（只增）。本脚本：
- 待办 = 登记里「远端当前 xet_hash 仍等于登记值」的文件；重压覆盖后哈希变了，自然出列，不用另记完成清单。
- 两阶段登记：云端同步前先登记意向（哈希留空），核对后再登记哈希。只有意向、远端已有的文件（取消卡在两步之间）
  由 adopt 补登记远端当前哈希，再照常重压。parquet 文件尾只记压缩算法、不记级别，不能靠读文件尾找漏登记的。
- 按路径哈希分给 N 个分片（workflow 的 matrix 并行跑）；按组处理（每组至多 GROUP 个文件、GROUP_BYTES 字节）：
  一次批量下载 → 每个文件读 → 写 zstd 19 → 读回逐值比较 → 上传前一次查这组远端哈希没变 → 一次批量覆盖上传 → 一次查远端
  大小核对。任何一步不对就跳过那个文件（下一轮再试），不覆盖。
- 2026-12-18 起按组批量（见 run.py 的 429 说明）：以前每个 1 MB 小文件单独起 hf 进程下载、列两次目录、上传，约 6 次 API、
  两个 xet 令牌一个文件，8 个进程一起跑每 5 分钟近千次，和下载队列一起把账户的 HF 限流打满。现在一组约 7 次 API；
  待办也只按本分片的路径查（paths-info），不再整库列目录。
- 不占 ThetaData 会话，可与下载队列同时跑；只碰盘中月文件（写一次不再改），不碰 EOD / OI（会反复并成年文件）。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cloud as C  # noqa: E402
import polars as pl  # noqa: E402
from polars.testing import assert_frame_equal  # noqa: E402

R = C.R
WORK = R.IB2 / 'temp' / 'recompress'
GROUP, GROUP_BYTES = 40, 3 * 1024 ** 3     # 一组至多 40 个文件、3 GB（runner 盘 14 GB，重写时源和结果各一份）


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


def pending(reg: dict[str, str], shard: int, shards: int, intents: set[str] = frozenset()) -> list[tuple[str, str, int]]:
    """远端当前哈希仍等于登记值、且落在本分片的文件（路径, 哈希, 字节）；只有意向、远端已有的先补登记（adopt）再算进来。
    只按本分片的路径查远端（每 1000 个路径一次 paths-info），不整库列目录。"""
    C.HASHES.clear()
    head = f'{R.REMOTE}/'
    mine = sorted(k for k in {*reg, *intents} if _mine(k, shard, shards))
    sizes = {}
    for path, (size, h, _) in R.paths_info(head + k for k in mine).items():
        C.HASHES[path[len(head):]] = h
        sizes[path[len(head):]] = size
    reg = {**reg, **adopt(set(intents), reg, shard, shards)}
    return [(k, h, sizes[k]) for k, h in sorted(reg.items()) if C.HASHES.get(k) == h and _mine(k, shard, shards)]


def groups(todo, n: int, cap: int):
    """按顺序切组：每组至多 n 个文件、合计至多 cap 字节（单个超过 cap 的自成一组）。"""
    out, cur, size = [], [], 0
    for item in todo:
        if cur and (len(cur) >= n or size + item[2] > cap):
            out.append(cur)
            cur, size = [], 0
        cur.append(item)
        size += item[2]
    if cur:
        out.append(cur)
    return out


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


def _paths(rel: str) -> tuple[Path, Path]:
    src = WORK / 'f' / rel
    return src, src.with_name(src.stem + '.z19.parquet')


def convert(rel: str) -> tuple[str, int | None, str]:
    """子进程：把已下载的 src 重写成 dst 并读回比较。返回 (路径, 行数或 None, 出错原文)。"""
    src, dst = _paths(rel)
    try:
        return rel, rewrite(src, dst), ''
    except Exception as e:  # noqa: BLE001
        dst.unlink(missing_ok=True)
        return rel, None, f'{type(e).__name__} {str(e)[-200:]}'


def one_group(group, ex) -> list[str]:
    """一组文件：一次下载 → 并行重写 → 一次查哈希 → 一次上传 → 一次核对。返回每个文件一行结果（ok / 跳过）。"""
    head = f'{R.REMOTE}/'
    t0 = time.time()
    lines, seen = [], set()
    try:
        R.fetch([(head + rel, _paths(rel)[0]) for rel, _, _ in group])
        done = {}
        for rel, rows, err in ex.map(convert, [rel for rel, _, _ in group]):
            if rows is None:
                lines.append(f'跳过 {rel}：{err or "没下载到"}')
                seen.add(rel)
            else:
                done[rel] = rows
        now = R.paths_info(head + rel for rel in done)
        send = []
        for rel, expect, _ in group:
            if rel not in done:
                continue
            h = now.get(head + rel, (None, None, 0))[1]
            if h != expect:
                lines.append(f'跳过 {rel}：远端哈希已变（{expect[:8]} → {str(h)[:8]}），不覆盖')
                seen.add(rel)
                continue
            send.append((_paths(rel)[1], head + rel))
        R.upload(send)
        after = R.paths_info(b for _, b in send)
        for dst, path in send:
            rel = path[len(head):]
            size = after.get(path, (None,))[0]
            seen.add(rel)
            if size != dst.stat().st_size:
                lines.append(f'跳过 {rel}：上传后远端大小 {size} ≠ 本地 {dst.stat().st_size}（下一轮再试）')
            else:
                src = _paths(rel)[0]
                lines.append(f'ok {rel} {done[rel] / 1e6:.1f}M行 {src.stat().st_size / 1e6:.0f}→{dst.stat().st_size / 1e6:.0f} MB')
    except Exception as e:  # noqa: BLE001  一组失败不停整轮，这组下一轮再试
        lines += [f'跳过 {rel}：{type(e).__name__} {str(e)[-200:]}' for rel, _, _ in group if rel not in seen]
    finally:
        for rel, _, _ in group:
            for f in _paths(rel):
                f.unlink(missing_ok=True)
    print(f'一组 {len(group)} 个文件用时 {time.time() - t0:.0f}s', flush=True)
    return lines


def inventory(reg, intents) -> None:
    """手动派发时分片 0 先只读清点一遍 bucket（audit/inventory.py），写进日志和 Step Summary；出错不挡重压。"""
    try:
        sys.path.insert(0, str(HERE / 'audit'))
        import inventory as inv
        text = inv.report(reg, intents)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
                f.write(text + '\n\n')
    except Exception as e:  # noqa: BLE001
        print(f'清点失败：{type(e).__name__}: {str(e)[:300]}', flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--shard', type=int, default=0)
    ap.add_argument('--shards', type=int, default=1)
    ap.add_argument('--budget-min', type=float, default=300, help='到点不再派新文件')
    ap.add_argument('--procs', type=int, default=2, help='同时重压的文件数（一个 trade-quote 月文件读进来要几 GB 内存）')
    a = ap.parse_args(argv)
    t0 = time.time()
    reg, intents = registered()
    if a.shard == 0 and os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch':
        inventory(reg, intents)
        if (HERE / 'audit' / 'REPAIR_PRUNE_GO').exists():   # 一次性：补漏清单拿掉补不了 / 不用补的条目（只改清单），用完删开关
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'repair_prune.py')], timeout=20 * 60, check=False)
        if (HERE / 'audit' / 'FULLCHECK_GO').exists():      # 一次性：只读全面核查（12-21 用户要），用完删开关
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'fullcheck.py')], timeout=170 * 60, check=False)
        if (HERE / 'audit' / 'DECROWS_GO').exists():        # 一次性：12 月每天补逐日数行（只读），用完删开关
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'decrows.py')], timeout=110 * 60, check=False)
        if (HERE / 'audit' / 'SUPERDIAG_GO').exists():      # 一次性：没通过核对的旧规格文件缺的是什么（只读），用完删开关
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'superdiag.py')], timeout=30 * 60, check=False)
        if (HERE / 'audit' / 'SUPERMERGE_GO').exists():     # 一次性：把宽规格文件真缺、旧规格文件里有的行补进宽文件（先备份），用完删开关
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'supermerge.py')], timeout=90 * 60, check=False)
        if (HERE / 'audit' / 'POOLREPORT_GO').exists():     # 一次性：扩池名单明细（只读），用完删开关
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'poolreport.py')], timeout=30 * 60, check=False)
        if (HERE / 'audit' / 'CLEANUP_GO').exists():
            # 单独进程：hf_xet 下载起的线程留在本进程里，后面 fork 出的重压子进程会卡死（12-18 分片 0 因此空等 1 小时 47 分）
            try:
                subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'cleanup.py')], timeout=150 * 60, check=False)
            except subprocess.TimeoutExpired:
                print('CLEANUP 出错：核对删除超过 150 分钟，停下', flush=True)
    if os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch' and (HERE / 'audit' / 'SUPERSEDE_GO').exists():
        # 一次性：核对后删除被宽规格盖住的旧规格文件（用户 12-24 同意），按分片分着做，时间到下次接着做；用完删开关
        try:
            extra = ['--classify'] if (HERE / 'audit' / 'SUPERSEDE_GO').read_text().strip() == 'classify' else []
            subprocess.run([sys.executable, '-B', str(HERE / 'audit' / 'supersede.py'), '--shard', str(a.shard),
                            '--shards', str(a.shards), '--budget-min', '250', *extra], timeout=280 * 60, check=False)
        except subprocess.TimeoutExpired:
            print('SUPER 出错：超过 280 分钟，停下', flush=True)
    todo = pending(reg, a.shard, a.shards, intents)
    print(f'登记 {len(reg)} 个（另有只登记意向 {len(intents)} 个），本分片 {a.shard}/{a.shards} 待重压 {len(todo)} 个', flush=True)
    done = skipped = 0
    with ProcessPoolExecutor(a.procs) as ex:
        for group in groups(todo, GROUP, GROUP_BYTES):
            if time.time() - t0 >= a.budget_min * 60:
                break
            for line in one_group(group, ex):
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
