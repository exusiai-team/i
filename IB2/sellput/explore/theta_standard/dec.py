"""B15 补 2026-12（issue #10，2026-12-17 用户定：订阅 12 月底停，等不到 12 月走完再按整月下）。
cloud.py 每轮走到占位批 B15 时起本脚本做子进程（占 ThetaData 会话）：把 12 月已经走完、还没下的日子按 manifest.dec_specs 的
全部规格下成月内短块（thetadl --partial --cache），一项规格下完就传 bucket、记一次进度，下一项接着下。
python -B IB2/sellput/explore/theta_standard/dec.py [--plan]      --plan 只列每项规格这次要下的日子，不联网 ThetaData

- 存放：bucket partial/2026-12/<规格>/<起MMDD>-<止MMDD>/<数据集>/...（hive 布局，与主数据同列）。月内短块与整月文件同名，
  所以单独放 partial/，不进 extra/，主数据的队列、补漏、重压缩都不碰它；读的时候把同一规格各段按日期接起来。
- 进度：本目录 dec.json（不入库；bucket _meta/partial/dec.json 是正本，cloud.py 每轮开跑先拉回）记每项规格下到哪天，
  through = 各项里最早的那个。12-31 下进来以后 manifest 不再排 B15。
- 某项失败（返回非 0）：这一项这一次的文件不传、进度不动，接着下后面的项，最后返回 1，下一轮从这一项重下。
- 订阅哪天停不知道（2026-12-17 用户说不清）：每次有新日子要下时先探一下——登录看期权档位，再请求一天 SPY EOD。
  只有服务端明确说没权限 / 未认证 / 档位低于 Standard（连试两次都这样）才记 ended、返回 0，manifest 从此不排 B15；
  断线、超时之类照常算这次失败，下次再探。cloud.py 在其它批都完成后守着 B15，每过完一天补一天，直到 12-31 或 ended。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run as R  # noqa: E402  （run 把 download/ 加进 sys.path，并带上 manifest、thetadl）

T, M = R.T, R.M
FIRST = date(2026, 12, 1)
LAST = date.fromisoformat(M.DEC_LAST)
WORK = R.IB2 / 'temp' / 'dec'
REMOTE = 'partial/2026-12'
META = '_meta/partial/dec.json'
ZSTD = '3'      # 两三周的量，不进重压缩；用快的级别省 CPU


HOLIDAYS = {date(2026, 12, 25)}   # 12 月里的美股休市日（12-24 提早收盘，照样有数据）

# 2026-12-23 发现：12-18、12-21、12-22 是半夜刚过就去取的，ThetaData 还没出，全部 0 行却照样记成「已下到」。
# 一次性把进度退回第一个缺的日子重补：核心与扩池各项退到 12-17；SPCX / ANT 与 13 只（ipo-*、long13-*）12-18 已有，退到 12-18。
REWIND_ID = '2026-12-23'
REWIND_TO = {'ipo-': '2026-12-18', 'long13-': '2026-12-18', '': '2026-12-17'}


def rewind(state: dict, log=print) -> bool:
    """按 REWIND_TO 把各项进度退回（只往回退，不往前推），每个 REWIND_ID 只做一次；做了返回 True。"""
    if state.get('rewound') == REWIND_ID:
        return False
    for name, done in list(state['specs'].items()):
        if name.startswith('pool2-'):          # 2,765 只那份 12-19 用户定不再补，原样留着
            continue
        to = next(v for k, v in REWIND_TO.items() if name.startswith(k))
        if done > to:
            log(f'B15 {name} 进度 {done} 退回 {to}（那几天当时取到的是空的）')
            state['specs'][name] = to
    state['rewound'] = REWIND_ID
    return True


def trading_days(a: date, b: date) -> list[date]:
    out, d = [], a
    while d <= b:
        if d.weekday() < 5 and d not in HOLIDAYS:
            out.append(d)
        d += timedelta(days=1)
    return out


def day_rows(cache: Path) -> dict[int, int] | None:
    """cache 下全部 parquet 按 date 列（YYYYMMDD）数行数；一个都读不到 date 列时返回 None（判断不了，不拦）。"""
    import polars as pl
    out: dict[int, int] = {}
    seen = False
    for f in cache.rglob('*.parquet'):
        try:
            if 'date' not in pl.read_parquet_schema(f):
                continue
            df = pl.read_parquet(f, columns=['date'])
        except Exception:  # noqa: BLE001
            continue
        seen = True
        if df.height == 0:
            continue
        t, d = df.schema['date'], pl.col('date')
        if t.is_integer() and df['date'].min() > 10_000_000:
            key = d.cast(pl.Int64)
        elif t == pl.String:
            key = d.str.replace_all('-', '').str.slice(0, 8).cast(pl.Int64)
        else:
            key = d.cast(pl.Date).dt.strftime('%Y%m%d').cast(pl.Int64)
        for k, n in df.group_by(key.alias('k')).len().iter_rows():
            out[k] = out.get(k, 0) + n
    return out if seen else (None if any(cache.rglob('*.parquet')) else {})


def load(path: Path | None = None) -> dict:
    try:
        return json.loads((path or M.DEC_FILE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'specs': {}, 'runs': []}


def todo(state: dict, specs, through: date) -> list[tuple[str, list[str], date]]:
    """每项规格这次从哪天下起：上次下到的后一天（没下过是 12-01）；已经到 through 的不排。"""
    out = []
    for name, args in specs:
        done = state['specs'].get(name)
        start = date.fromisoformat(done) + timedelta(days=1) if done else FIRST
        if start <= through:
            out.append((name, args, start))
    return out


def window(args: list[str], start: date, end: date, cache: Path) -> list[str]:
    """把规格里的 --start / --end 换成这一次的日子，加 --partial、--cache 写单独的数据根。"""
    a = list(args)
    a[a.index('--start') + 1] = start.isoformat()
    a[a.index('--end') + 1] = end.isoformat()
    return [*a, '--partial', '--cache', str(cache), '--zstd-level', ZSTD]


def overall(state: dict, specs) -> str | None:
    got = [state['specs'].get(n) for n, _ in specs]
    return None if not got or None in got else min(got)


PROBE_TRIES, PROBE_PAUSE = 2, 60


def _denied(e: BaseException) -> str | None:
    """服务端明确拒绝（check_tier 的档位不够，或 _kind 判成 denied）→ 原文；其它错误 → None。"""
    if isinstance(e, SystemExit):
        return str(e)
    return f'{type(e).__name__}: {str(e)[:200]}' if T._kind(e) == 'denied' else None


def probe(log, day: date = FIRST, sleep=time.sleep) -> str | None:
    """订阅还在不在：返回 None = 还在；返回原因 = 连续 PROBE_TRIES 次被明确拒绝。断线、超时等照抛（这次算失败，下次再探）。"""
    reason = None
    for attempt in range(PROBE_TRIES):
        try:
            c = T.make_client('standard')
            try:
                log(f'B15 订阅档位：{dict(c._client.subscription_info())}')
            except Exception:  # noqa: BLE001  （只为留个记录）
                pass
            c.option_history_eod(symbol='SPY', expiration='*', start_date=day, end_date=day, max_dte=7)
            return None
        except BaseException as e:  # noqa: BLE001  （SystemExit 来自 check_tier）
            if isinstance(e, Exception) and T._kind(e) == 'nodata':
                return None
            reason = _denied(e)
            if reason is None:
                raise
            log(f'B15 探订阅被拒（第 {attempt + 1} 次）：{reason}')
            if attempt < PROBE_TRIES - 1:
                sleep(PROBE_PAUSE)
    return reason


def save(state: dict) -> None:
    M.DEC_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding='utf-8')
    R.hf(['uvx', 'hf', 'buckets', 'cp', str(M.DEC_FILE), f'hf://buckets/{R.BUCKET}/{META}'])


def summary_line(state: dict) -> str:
    t = state.get('through')
    line = f'12 月已下到 {t}' if t else '12 月还没下完一轮'
    end = state.get('ended')
    return f'{line}；{end["at"][:10]} 起 ThetaData 拒绝访问（订阅已停），不再补' if end else line


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--plan', action='store_true', help='只列每项规格这次要下的日子，不联网 ThetaData')
    a = ap.parse_args(argv)
    log = lambda s: print(s, flush=True)
    through = min(T.ready_day(), LAST)
    specs = M.dec_specs(M.load_pool())
    state = load()
    if not a.plan and rewind(state, log):       # 只改内存：下完第一项保存时一起写回（探订阅失败就下次再退，结果一样）
        state['through'] = overall(state, specs)
    jobs = todo(state, specs, through)
    log(f'B15 补 12 月：{len(specs)} 项规格，最近完整交易日 {through}，这次要下 {len(jobs)} 项'
        + ''.join(f'\n  {n}：{s} → {through}' for n, _, s in jobs))
    if a.plan or not jobs:
        return 0
    try:
        with T.SingleSession():          # 与 thetadl.main 同一把锁，探完就放，T.main 再自己拿
            reason = probe(log)
    except BaseException as e:  # noqa: BLE001
        log(f'B15 探订阅失败（{type(e).__name__}: {str(e)[:200]}），这次不下，下次再探')
        return 1
    if reason:
        state['ended'] = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'detail': reason}
        save(state)
        log(f'B15 结果：{summary_line(state)}')
        return 0
    failed = []
    for name, args, start in jobs:
        tag = f'{start:%m%d}-{through:%m%d}'
        cache = WORK / name / tag
        shutil.rmtree(WORK / name, ignore_errors=True)
        cache.mkdir(parents=True)
        log(f'B15 {name} {start} → {through}')
        rc = T.main(window(args, start, through, cache))
        if rc not in (0, None):
            failed.append(name)
            log(f'B15 {name} 失败（返回码 {rc}），这一项下一轮重下')
            continue
        # 交易日整项一行都没有 = ThetaData 那天还没出（不是没数据）：那天起都不算下完，过一阵再取
        rows = day_rows(cache)
        empty = [d for d in trading_days(start, through) if rows is not None and not rows.get(int(f'{d:%Y%m%d}'))]
        upto = through
        if empty:
            upto = empty[0] - timedelta(days=1)
            log(f'B15 {name} 这些交易日一行都没有，当作还没出、不算下完：{" ".join(f"{d:%m-%d}" for d in empty)}')
            failed.append(name)
            if upto < start:
                shutil.rmtree(WORK / name, ignore_errors=True)
                continue
            tag = f'{start:%m%d}-{upto:%m%d}'       # 之后那几天在这些文件里本来就没有行，下次从 upto 后一天重取，不会重复
        R.hf(['uvx', 'hf', 'buckets', 'sync', str(cache), f'hf://buckets/{R.BUCKET}/{REMOTE}/{name}/{tag}'])
        state['specs'][name] = upto.isoformat()
        state['through'] = overall(state, specs)
        state['runs'].append({'spec': name, 'start': start.isoformat(), 'through': upto.isoformat(),
                              'at': datetime.now(timezone.utc).isoformat(timespec='seconds')})
        save(state)
        shutil.rmtree(WORK / name, ignore_errors=True)
    log(f'B15 结果：{summary_line(state)}' + (f'；失败 {len(failed)} 项：{" ".join(failed)}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
