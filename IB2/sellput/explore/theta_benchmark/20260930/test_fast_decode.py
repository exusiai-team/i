"""fast_decode（已否决的实验）与 SDK 1.0.11 解码逐值相同的离线验证。python -B test_fast_decode.py
消息是手工构造的 protobuf（结构同服务端：每行一条 zstd 消息），只验证解码，不作研究数据。
"""
from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import zstandard
from polars.testing import assert_frame_equal
from thetadata import ThetaClient
from thetadata._proto.endpoints_pb2 import (CompressionAlgo, CompressionDescription, DataTable, DataValue,
                                            Price, ResponseData, TimeZone, ZonedDateTime)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fast_decode as T  # noqa: E402

OPTION_HEADERS = ['symbol', 'expiration', 'strike', 'right', 'created', 'last_trade', 'open', 'high', 'low', 'close',
                  'volume', 'count', 'bid_size', 'bid_exchange', 'bid', 'bid_condition', 'ask_size', 'ask_exchange',
                  'ask', 'ask_condition']


def message(headers, rows, algo=CompressionAlgo.ZSTD):
    table = DataTable(headers=headers)
    for row in rows:
        table.data_table.add().values.extend(row)
    data = table.SerializeToString()
    if algo == CompressionAlgo.ZSTD:
        data = zstandard.ZstdCompressor().compress(data)
    return ResponseData(compressed_data=data, compression_description=CompressionDescription(algo=algo))


def ms(d: date, hour=17) -> int:
    return int(datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc).timestamp() * 1000) + 659


def option_messages(a: date, b: date):
    out, d = [], a
    while d <= b:
        for strike, right in ((860000, 'PUT'), (870000, 'CALL')):
            out.append(message(OPTION_HEADERS, [[
                DataValue(text='QQQ'), DataValue(text=str(d + timedelta(days=3))), DataValue(price=Price(value=strike, type=7)),
                DataValue(text=right), DataValue(timestamp=ZonedDateTime(epoch_ms=ms(d))),
                DataValue(timestamp=ZonedDateTime(epoch_ms=ms(d, 4))), DataValue(price=Price(type=8)),
                DataValue(price=Price(type=8)), DataValue(price=Price(type=8)), DataValue(price=Price(value=15990, type=8)),
                DataValue(number=0), DataValue(number=0), DataValue(number=10), DataValue(number=7),
                DataValue(price=Price(value=15820, type=8)), DataValue(number=50), DataValue(number=2),
                DataValue(number=76), DataValue(price=Price(value=16200, type=8)), DataValue(number=50)]]))
        d += timedelta(days=1)
    return out


def sdk_frame(messages):
    sdk = ThetaClient.__new__(ThetaClient)
    sdk.dataframe_type = 'polars'
    return sdk._convert_response_stream(iter(messages))


def chunks(messages):
    return T.Drained((m.compression_description.algo, m.compressed_data) for m in messages)


class DecodeTests(unittest.TestCase):
    def assert_same_as_sdk(self, messages, columns=None):
        ref = sdk_frame(messages)
        got = T.decode_chunks(chunks(messages), columns)
        if columns is not None:
            ref = ref.select([c for c in ref.columns if c in columns])
        assert_frame_equal(got, ref, check_exact=True)
        return got

    def test_option_rows_match_sdk(self):
        got = self.assert_same_as_sdk(option_messages(date(2026, 8, 3), date(2026, 8, 7)))
        self.assertEqual(got.schema['created'], pl.Datetime('ms', 'America/New_York'))
        self.assertEqual(set(got['open']), {0.0})       # type≠0、value 省略 → 0.0；只有 type=0 才是 NaN
        self.assert_same_as_sdk(option_messages(date(2026, 8, 3), date(2026, 8, 4)), T.COLUMNS['option-eod'])

    def test_every_value_kind_and_mixed_columns(self):
        headers = ['t', 'n', 'p', 'ny', 'utc', 'b', 'null', 'unset', 'mixed_price', 'mixed_zone']
        rows = [
            [DataValue(text='a'), DataValue(number=-3), DataValue(price=Price(value=-125, type=10)),
             DataValue(timestamp=ZonedDateTime(epoch_ms=1785792203659, zone=TimeZone.NEW_YORK)),
             DataValue(timestamp=ZonedDateTime(epoch_ms=1785792203001, zone=TimeZone.UTC)), DataValue(boolean=True),
             DataValue(null_value=0), DataValue(), DataValue(price=Price(value=1, type=9)),
             DataValue(timestamp=ZonedDateTime(epoch_ms=1785792203659, zone=TimeZone.NEW_YORK))],
            [DataValue(text=''), DataValue(number=2 ** 40), DataValue(price=Price(value=7, type=0)),
             DataValue(timestamp=ZonedDateTime(epoch_ms=0, zone=TimeZone.NEW_YORK)),
             DataValue(timestamp=ZonedDateTime(epoch_ms=1, zone=TimeZone.UTC)), DataValue(boolean=False),
             DataValue(null_value=0), DataValue(), DataValue(null_value=0),
             DataValue(timestamp=ZonedDateTime(epoch_ms=1785792203000, zone=TimeZone.UTC))],
        ]
        self.assert_same_as_sdk([message(headers, [row]) for row in rows])
        self.assert_same_as_sdk([message(headers, rows)])            # 一条消息多行
        self.assert_same_as_sdk([message(headers, rows, CompressionAlgo.NONE)])

    def test_inconsistent_headers_fall_back_to_sdk(self):
        a = message(['x', 'y'], [[DataValue(number=1), DataValue(text='a')]])
        b = message(['y', 'x'], [[DataValue(text='b'), DataValue(number=2)]])
        got = self.assert_same_as_sdk([a, b])
        self.assertEqual(got['x'].to_list(), [1, 2])
        self.assert_same_as_sdk([a, b], ('x',))

    def test_empty_responses(self):
        self.assertTrue(T.decode_chunks(T.Drained()).is_empty())
        self.assert_same_as_sdk([message(['x'], [])])

    def test_decode_restores_gc_state(self):
        import gc
        T.decode_chunks(chunks(option_messages(date(2026, 8, 3), date(2026, 8, 3))))
        self.assertTrue(gc.isenabled())
        gc.disable()
        try:
            T.decode_chunks(chunks(option_messages(date(2026, 8, 3), date(2026, 8, 3))))
            self.assertFalse(gc.isenabled())
        finally:
            gc.enable()


if __name__ == '__main__':
    unittest.main(verbosity=2)
