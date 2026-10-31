"""data/extra 的 hive 布局：端点归哪个数据集、分区目录拼法、按窗口列分区、scan 读出分区键与原值、混入子集能查出来；
COMPACT 数据集的月文件并成年区间文件（compact）、旧布局搬平（flatten）、区间重叠能查出来。"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import hive as H


def quote(n=2, sym='SPXW', k=0):
    return pl.DataFrame({'symbol': [sym] * n, 'expiration': ['2024-04-05'] * n, 'strike': [5000.0 + 100 * k + i for i in range(n)]})


class HiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'extra'

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, ds, sym, ym, name, df=None):
        p = H.path(ds, sym, name, ym // 100, ym % 100, self.root)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.suffix == '.parquet':
            (quote() if df is None else df).write_parquet(p)
        else:
            p.write_text('', encoding='utf-8')
        return p

    def test_dataset_of_endpoints(self):
        cases = {('option-eod', None): 'option_eod', ('put-eod', None): 'option_eod', ('option-oi', None): 'option_oi',
                 ('option-quote', '1m'): 'option_quote_1m', ('option-quote', '5m'): 'option_quote_5m',
                 ('option-at-time', None): 'option_at', ('events', None): 'option_events'}
        for (endpoint, iv), ds in cases.items():
            self.assertEqual(H.dataset_of(endpoint, {'interval': iv} if iv else {}), ds, endpoint)
            self.assertEqual(H.depth(ds), 'year' if ds in ('option_events', 'option_eod', 'option_oi') else 'month')
        self.assertEqual({H.depth(d) for d in ('option_eod', 'option_oi', 'ohlc_1m')}, {'year'})
        self.assertEqual(H.COMPACT, {'option_eod', 'option_oi', 'ohlc_1m'})

    def test_path_follows_layout_depth(self):
        r = Path('/r')
        self.assertEqual(H.path('option_at', 'SPY', 'f.parquet', 2024, 4, r).as_posix(),
                         '/r/option_at/underlying=SPY/year=2024/month=04/f.parquet')
        self.assertEqual(H.path('option_eod', 'SPY', 'f.parquet', 2024, 4, r).as_posix(),
                         '/r/option_eod/underlying=SPY/year=2024/f.parquet')
        self.assertEqual(H.path('option_events', 'AAPL', 'AAPL_20240131.parquet', 2024, root=r).as_posix(),
                         '/r/option_events/underlying=AAPL/year=2024/AAPL_20240131.parquet')
        self.assertEqual(H.path('yf_daily', '_GSPC', '_GSPC.parquet', root=r).as_posix(),
                         '/r/yf_daily/underlying=_GSPC/_GSPC.parquet')
        self.assertEqual(H.path('ib_1d', 'SOXL', 'x.parquet', root=r).as_posix(), '/r/ib_1d/underlying=SOXL/x.parquet')
        with self.assertRaises(KeyError):
            H.path('nope', 'X', 'x.parquet', root=r)

    def test_write_and_scan_every_depth(self):
        df = quote(2, 'SPY')
        H.write(df, 'yf_daily', 'SPY', 'SPY.parquet', root=self.root)
        H.write(df, 'option_events', 'SPY', 'SPY_20240131.parquet', 2024, root=self.root)
        self.assertEqual(H.scan('yf_daily', 'SPY', root=self.root).collect().columns, [*df.columns, 'underlying'])
        self.assertEqual(H.scan('option_events', 'SPY', root=self.root).collect()['year'].to_list(), [2024, 2024])
        self.assertEqual(list(self.root.rglob('*.tmp')), [])
        with self.assertRaises(FileNotFoundError):
            H.scan('yf_daily', 'QQQ', root=self.root)

    def test_scan_with_sym_reads_only_pruned_partitions(self):
        for ym, n in ((202403, 1), (202404, 2), (202405, 3)):
            self.put('option_at', 'SPY', ym, f'SPY_at1600_dte120_{ym}.parquet', quote(n, 'SPY'))
        self.put('option_at', 'IWM', 202404, 'IWM_at1600_dte120_202404.parquet', quote(5, 'IWM'))
        got = H.scan('option_at', 'SPY', date(2024, 4, 10), date(2024, 5, 2), root=self.root).collect()
        self.assertEqual(sorted(set(zip(got['year'], got['month']))), [(2024, 4), (2024, 5)])
        self.assertEqual((got.height, set(got['underlying'])), (5, {'SPY'}))
        # 按年分区的数据集：同一年的文件放一个年目录，scan 只带 year 列
        for ym in (202403, 202504):
            self.put('option_eod', 'SPY', ym, f'SPY_eod_dte120_{ym}.parquet', quote(1, 'SPY'))
        got = H.scan('option_eod', 'SPY', date(2024, 4, 10), date(2024, 5, 2), root=self.root).collect()
        self.assertEqual((got.height, got['year'].to_list(), 'month' in got.columns), (1, [2024], False))

    def test_scan_reads_hive_keys_and_original_values(self):
        a = quote(2, 'SPY')
        self.put('option_at', 'SPY', 202403, 'SPY_at1600_dte120_202403.parquet', a)
        self.put('option_at', 'SPY', 202404, 'SPY_at1600_dte120_202404.parquet', quote(3, 'SPY'))
        self.put('option_at', 'IWM', 202403, 'IWM_at1600_dte120_202403.parquet', quote(1, 'IWM'))
        self.put('option_at', 'COIN', 202001, 'COIN_at1600_dte120_202001.nodata')
        got = H.scan('option_at', root=self.root).filter((pl.col('underlying') == 'SPY') & (pl.col('month') == 3)).collect()
        assert_frame_equal(got.drop('underlying', 'year', 'month'), a)
        self.assertEqual(got.schema['year'], pl.Int16)
        # 年分区的数据集：整数据集 glob 读区间文件，年成列、没有 month 列
        b = quote(3, 'SPY')
        self.put('option_eod', 'SPY', 202403, 'SPY_eod_dte120_202403-202404.parquet', b)
        got = H.scan('option_eod', root=self.root).collect()
        assert_frame_equal(got.drop('underlying', 'year'), b)
        self.assertEqual((got.schema['year'], got['year'].unique().to_list(), 'month' in got.columns), (pl.Int16, [2024], False))

    def test_dirs_prunes_to_the_requested_window(self):
        for ym in (202311, 202312, 202401, 202402, 202403):
            self.put('option_at', 'IWM', ym, f'IWM_at1600_dte120_{ym}.parquet')
            self.put('option_eod', 'IWM', ym, f'IWM_eod_dte120_{ym}.parquet')
        names = lambda *ab: [(p.parent.name, p.name) for p in H.dirs('option_at', 'IWM', self.root, *ab)]
        self.assertEqual(len(names()), 5)
        self.assertEqual(names(date(2023, 12, 15), date(2024, 2, 1)),
                         [('year=2023', 'month=12'), ('year=2024', 'month=01'), ('year=2024', 'month=02')])
        self.assertEqual(names(date(2024, 2, 10), date(2024, 2, 10)), [('year=2024', 'month=02')])
        self.assertEqual(names(date(2025, 1, 1), date(2025, 12, 31)), [])
        self.assertEqual(H.dirs('option_at', 'NONE', self.root), [])
        # 年分区只按年剪枝：窗口落在哪几年就列哪几个年目录
        yd = lambda *ab: [p.name for p in H.dirs('option_eod', 'IWM', self.root, *ab)]
        self.assertEqual((yd(), yd(date(2023, 12, 15), date(2024, 2, 1)), yd(date(2024, 2, 10), date(2024, 2, 10)),
                          yd(date(2025, 1, 1), date(2025, 12, 31))), (['year=2023', 'year=2024'], ['year=2023', 'year=2024'],
                                                                      ['year=2024'], []))

    def test_audit_flags_partitions_with_two_specs(self):
        self.put('option_eod', 'SPY', 202403, 'SPY_eod_dte120_202403.parquet')
        self.put('option_eod', 'SPY', 202404, 'SPY_eod_dte120_202404.parquet')
        self.put('option_eod', 'SPY', 202404, 'SPY_eod_dte50_202404.parquet')
        self.put('option_quote_1m', 'RUTW', 202008, 'RUTW_quote_1m_0930-1615_dte45_202008.parquet')
        H.path('option_quote_1m', 'RUTW', 'RUTW_quote_1m_0930-1615_dte45_202008.gaps.json', 2020, 8, self.root).write_text('{}')
        self.put('option_oi', 'COIN', 202001, 'COIN_oi_dte120_202001.nodata')
        bad = H.audit(self.root)
        self.assertEqual([p for p, _ in bad], ['option_eod/underlying=SPY/year=2024'])
        self.assertEqual(H.main(['audit', '--root', str(self.root)]), 1)

    # ---- COMPACT：月文件 → 年区间文件 ----
    def folder(self, ds='option_eod', sym='SPY', y=2026):
        return H.path(ds, sym, 'x', y, 1, self.root).parent

    def names(self, folder):
        return sorted(p.name for p in folder.iterdir())

    def months(self, *yms, spec='SPY_eod_dte120', n=2):
        """每月一个月文件（行不同），返回 [(月, 文件, 内容)]。"""
        out = []
        for k, ym in enumerate(yms):
            df = quote(n, 'SPY', k)
            out.append((ym, self.put('option_eod', 'SPY', ym, f'{spec}_{ym}.parquet', df), df))
        return out

    def test_span_tag_next_month(self):
        self.assertEqual(H.span('SPY_eod_dte120_202601.parquet'), ('SPY_eod_dte120', 202601, 202601, False))
        self.assertEqual(H.span('SPY_eod_dte120_202601-202603.nodata'), ('SPY_eod_dte120', 202601, 202603, True))
        self.assertIsNone(H.span('SPY_eod_dte120_202601.gaps.json'))
        self.assertIsNone(H.span('SPY_20240131.parquet'))
        self.assertEqual((H.tag(202601, 202601), H.tag(202601, 202603)), ('202601', '202601-202603'))
        self.assertEqual((H.next_month(202611), H.next_month(202612)), (202612, 202701))

    def test_compact_merges_consecutive_months_in_order(self):
        ms = self.months(202601, 202602, 202603)
        made = H.compact(self.folder())
        out = self.folder() / 'SPY_eod_dte120_202601-202603.parquet'
        self.assertEqual(made, [out])
        assert_frame_equal(pl.read_parquet(out), pl.concat([df for _, _, df in ms]))
        self.assertEqual(self.names(self.folder()), [out.name])     # 月文件删了，没有残留临时文件
        self.assertEqual(H.compact(self.folder()), [])              # 再并一次什么都不做

    def test_compact_appends_new_month_to_existing_range(self):
        a, b, c = quote(2, 'SPY', 0), quote(2, 'SPY', 1), quote(3, 'SPY', 2)
        old = self.put('option_eod', 'SPY', 202601, 'SPY_eod_dte120_202601-202602.parquet', pl.concat([a, b]))
        self.put('option_eod', 'SPY', 202603, 'SPY_eod_dte120_202603.parquet', c)
        made = H.compact(self.folder())          # 当年每月重写：旧区间 + 新月 → 新区间
        out = self.folder() / 'SPY_eod_dte120_202601-202603.parquet'
        self.assertEqual(made, [out])
        assert_frame_equal(pl.read_parquet(out), pl.concat([a, b, c]))
        self.assertEqual((self.names(self.folder()), old.exists()), ([out.name], False))

    def test_compact_does_not_merge_across_a_gap(self):
        self.months(202601, 202603)
        self.assertEqual(H.compact(self.folder()), [])
        self.assertEqual(self.names(self.folder()), ['SPY_eod_dte120_202601.parquet', 'SPY_eod_dte120_202603.parquet'])
        self.months(202604)                      # 3、4 月连续，并起来；1 月仍单独留着，区间名不盖 2 月
        H.compact(self.folder())
        self.assertEqual(self.names(self.folder()), ['SPY_eod_dte120_202601.parquet', 'SPY_eod_dte120_202603-202604.parquet'])

    def test_compact_year_dirs_are_independent(self):
        # 年目录各管各的：12 月和下一年 1 月不在同一目录，不会被并
        self.put('option_eod', 'SPY', 202512, 'SPY_eod_dte120_202512.parquet')
        self.put('option_eod', 'SPY', 202601, 'SPY_eod_dte120_202601.parquet')
        self.assertEqual([H.compact(d) for d in H.dirs('option_eod', 'SPY', self.root)], [[], []])

    def test_compact_nodata_months(self):
        for ym in (202601, 202602, 202603):
            self.put('option_eod', 'SPY', ym, f'SPY_eod_dte120_{ym}.nodata')
        made = H.compact(self.folder())
        self.assertEqual([p.name for p in made], ['SPY_eod_dte120_202601-202603.nodata'])
        self.assertEqual(self.names(self.folder()), ['SPY_eod_dte120_202601-202603.nodata'])
        # 有数据与无数据混着：区间文件只留有数据的行，无数据的月被区间盖住
        f = self.folder('option_eod', 'IWM')
        a, c = quote(2, 'IWM', 0), quote(2, 'IWM', 2)
        self.put('option_eod', 'IWM', 202601, 'IWM_eod_dte120_202601.parquet', a)
        self.put('option_eod', 'IWM', 202602, 'IWM_eod_dte120_202602.nodata')
        self.put('option_eod', 'IWM', 202603, 'IWM_eod_dte120_202603.parquet', c)
        self.put('option_eod', 'IWM', 202604, 'IWM_eod_dte120_202604.nodata')
        H.compact(f)
        self.assertEqual(self.names(f), ['IWM_eod_dte120_202601-202604.parquet'])
        assert_frame_equal(pl.read_parquet(f / 'IWM_eod_dte120_202601-202604.parquet'), pl.concat([a, c]))

    def test_compact_deletes_leftover_covered_by_range(self):
        a, b, c = (quote(2, 'SPY', k) for k in range(3))
        rng = self.put('option_eod', 'SPY', 202601, 'SPY_eod_dte120_202601-202603.parquet', pl.concat([a, b, c]))
        self.put('option_eod', 'SPY', 202602, 'SPY_eod_dte120_202602.parquet', b)     # 上次换上区间文件后没删完
        self.put('option_eod', 'SPY', 202603, 'SPY_eod_dte120_202603.nodata')
        self.assertEqual(H.compact(self.folder()), [])
        self.assertEqual(self.names(self.folder()), [rng.name])
        assert_frame_equal(pl.read_parquet(rng), pl.concat([a, b, c]))

    def test_compact_schema_mismatch_raises_and_leaves_files(self):
        a = quote(2, 'SPY', 0)
        b = quote(2, 'SPY', 1).with_columns(pl.col('strike').cast(pl.Int64))     # 供应商改过列类型
        self.put('option_eod', 'SPY', 202601, 'SPY_eod_dte120_202601.parquet', a)
        self.put('option_eod', 'SPY', 202602, 'SPY_eod_dte120_202602.parquet', b)
        with self.assertRaises(ValueError):
            H.compact(self.folder())
        self.assertEqual(self.names(self.folder()), ['SPY_eod_dte120_202601.parquet', 'SPY_eod_dte120_202602.parquet'])
        assert_frame_equal(pl.read_parquet(self.folder() / 'SPY_eod_dte120_202601.parquet'), a)
        assert_frame_equal(pl.read_parquet(self.folder() / 'SPY_eod_dte120_202602.parquet'), b)

    def test_compact_merges_each_spec_separately(self):
        self.months(202601, 202602)
        self.months(202601, 202602, spec='SPY_put_eod_dte10')
        H.compact(self.folder())
        self.assertEqual(self.names(self.folder()),
                         ['SPY_eod_dte120_202601-202602.parquet', 'SPY_put_eod_dte10_202601-202602.parquet'])

    def test_audit_flags_overlapping_spans(self):
        self.put('option_eod', 'SPY', 202601, 'SPY_eod_dte120_202601-202603.parquet')
        self.put('option_eod', 'SPY', 202603, 'SPY_eod_dte120_202603.parquet')            # 与区间重叠
        self.put('option_eod', 'IWM', 202601, 'IWM_eod_dte120_202601-202602.parquet')
        self.put('option_eod', 'IWM', 202603, 'IWM_eod_dte120_202603.parquet')            # 首尾相接，不算重叠
        self.put('option_oi', 'QQQ', 202601, 'QQQ_oi_dte120_202601-202602.nodata')
        self.put('option_oi', 'QQQ', 202602, 'QQQ_oi_dte120_202602.parquet')              # nodata 区间与有数据月重叠
        bad = H.audit(self.root)
        self.assertEqual([p for p, _ in bad], ['option_eod/underlying=SPY/year=2026', 'option_oi/underlying=QQQ/year=2026'])
        self.assertEqual(H.main(['audit', '--root', str(self.root)]), 1)

    def test_flatten_moves_month_dirs_up(self):
        yd = self.folder('option_eod', 'SPY', 2024)
        for m in (3, 4):
            d = yd / f'month={m:02d}'
            d.mkdir(parents=True)
            quote(m).write_parquet(d / f'SPY_eod_dte120_2024{m:02d}.parquet')
        (yd / 'month=05').mkdir()
        (yd / 'month=05' / 'SPY_eod_dte120_202405.nodata').write_text('')
        before = {p.name: p.read_bytes() for p in yd.rglob('*') if p.is_file()}
        H.flatten(yd)
        self.assertEqual(self.names(yd), sorted(before))
        self.assertEqual({p.name: p.read_bytes() for p in yd.iterdir()}, before)        # 内容原样
        self.assertEqual([p.name for p in yd.iterdir() if p.is_dir()], [])
        self.assertEqual(len(H.compact(yd)), 1)

    def test_flatten_refuses_to_overwrite(self):
        yd = self.folder('option_eod', 'SPY', 2024)
        (yd / 'month=03').mkdir(parents=True)
        (yd / 'month=03' / 'f.parquet').write_bytes(b'a')
        (yd / 'f.parquet').write_bytes(b'b')
        with self.assertRaises(FileExistsError):
            H.flatten(yd)
        self.assertEqual(((yd / 'f.parquet').read_bytes(), (yd / 'month=03' / 'f.parquet').read_bytes()), (b'b', b'a'))


if __name__ == '__main__':
    unittest.main()
