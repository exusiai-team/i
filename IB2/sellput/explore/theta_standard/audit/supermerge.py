"""把宽规格文件真缺、旧规格文件里有的行补进宽规格文件（2026-12-24 分类出 52 个，merge_pairs.json）。用户 12-24：能补的都补。
宽文件同一合约·时刻已有的行一行不改；只加宽文件根本没有的合约·时刻（不加已到期合约的持仓量行）。加的行放在同一天原有行之后。
核对：原有行（含重复次数）都还在；旧文件里补的那些键现在都有；行数 = 原行数 + 补的行数。都满足才：
  原宽文件先备份到 _meta/backup/supermerge/<原路径>，再覆盖原路径，paths_info 核对大小。
补漏清单（_meta/repair remaining.json / gaps.json）点名的宽文件不碰，留给补漏流程。记录写 _meta/supersede/merged_<时间>.json，前缀 SMERGE。"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import supersede as S  # noqa: E402

R, pl = S.R, S.pl
WORK = S.WORK / 'merge'


def say(s):
    print(f'SMERGE {s}', flush=True)


def additions(old: pl.DataFrame, wide: pl.DataFrame) -> pl.DataFrame:
    old = old.select(wide.columns).cast(dict(wide.schema))
    keys = [c for c in S.KEYS if c in wide.columns]
    add = old.join(wide.select(keys).unique(), on=keys, how='anti', nulls_equal=True)
    if {'expiration', 'date'} <= set(add.columns):
        add = add.filter(pl.col('expiration').cast(pl.Int64) >= pl.col('date').cast(pl.Int64))
    return add.unique(maintain_order=True)


def merged(wide: pl.DataFrame, add: pl.DataFrame) -> pl.DataFrame:
    n = wide.height
    a = wide.with_row_index('_i')
    b = add.with_row_index('_i').with_columns(pl.col('_i') + n)
    out = pl.concat([a, b]).with_columns(S.ymd(wide).alias('_d') if wide.height else pl.lit(0).alias('_d'))
    return out.sort(['_d', '_i'], maintain_order=True).drop('_i', '_d')


def main() -> int:
    api = R.api()
    pairs = json.loads((HERE / 'merge_pairs.json').read_text(encoding='utf-8'))
    keep = S.protected()
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    done, skipped, failed = [], [], []
    for p in pairs:
        old, wide = p['old'], p['wide']
        if wide.rsplit('/', 1)[1] in keep:
            skipped.append(wide)
            say(f'补漏清单点名，不碰 {wide}')
            continue
        try:
            fo, fw, fn = WORK / 'o.parquet', WORK / 'w.parquet', WORK / 'n.parquet'
            api.download_bucket_files(R.BUCKET, [(old, str(fo)), (wide, str(fw))], raise_on_missing_files=True)
            o, w = pl.read_parquet(fo), pl.read_parquet(fw)
            add = additions(o, w)
            if add.height == 0:
                say(f'{wide}：没有要补的行（可能已补过），跳过')
                continue
            new = merged(w, add)
            keys = [c for c in S.KEYS if c in w.columns]
            ok = (new.height == w.height + add.height and S.missing(w, new) == 0 and S.missing(add, new) == 0
                  and new.columns == w.columns and new.schema == w.schema)
            if not ok:
                failed.append(wide)
                say(f'核对没过，不传 {wide}')
                continue
            new.write_parquet(fn, compression='zstd', compression_level=19, statistics=True)
            back = pl.read_parquet(fn)
            if not back.equals(new, null_equal=True):
                failed.append(wide)
                say(f'读回不一致，不传 {wide}')
                continue
            bak = f'_meta/backup/supermerge/{wide}'
            R.upload([(fw, bak)])
            if bak not in R.paths_info([bak]):
                failed.append(wide)
                say(f'备份没传上，不覆盖 {wide}')
                continue
            R.upload([(fn, wide)])
            info = R.paths_info([wide]).get(wide)
            sz = fn.stat().st_size
            days = {int(k): v for k, v in add.group_by(S.ymd(add).alias('d')).len().iter_rows()}
            if not info or info[0] != sz:
                failed.append(wide)
                say(f'覆盖后远端大小不对 {wide}：{info} vs {sz}（备份在 {bak}）')
                continue
            done.append({'wide': wide, 'from': old, 'added': add.height, 'days': days, 'backup': bak,
                         'keys_added': add.select(keys).unique().height})
            say(f'补上 {wide}：加 {add.height} 行，' + ' '.join(f'{k}:{v}' for k, v in sorted(days.items())))
        except Exception as e:  # noqa: BLE001
            failed.append(wide)
            say(f'出错 {wide}：{type(e).__name__}: {str(e)[:200]}')
        finally:
            for f in WORK.glob('*.parquet'):
                f.unlink()
    say(f'完：补了 {len(done)} 个文件 {sum(d["added"] for d in done)} 行；补漏清单点名没碰 {len(skipped)} 个；没成 {len(failed)} 个')
    rec = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'done': done, 'skipped': skipped, 'failed': failed}
    f = WORK / 'merged.json'
    f.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding='utf-8')
    R.upload([(f, f'_meta/supersede/merged_{rec["at"][:16].replace(":", "")}.json')])
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f'SMERGE 出错：{type(e).__name__}: {str(e)[:300]}', flush=True)
