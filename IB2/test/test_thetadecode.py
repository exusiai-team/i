"""download/thetadecode.py 离线验收：构造 SDK 的 protobuf 响应，快速解码与 SDK 原实现逐值、逐类型、逐行序相同，
SDK 会报错或类型靠 Python 列表推断的情形交回原实现。python -B -m unittest IB2/test/test_thetadecode.py"""
import sys
import unittest
from pathlib import Path

import zstandard
from polars.testing import assert_frame_equal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'download'))
import thetadecode as D  # noqa: E402
import thetadl as T  # noqa: E402
from thetadata import ThetaClient  # noqa: E402
from thetadata._proto.endpoints_pb2 import CompressionAlgo, DataTable, DataValue, ResponseData, TimeZone  # noqa: E402


class _Polars:
    dataframe_type = 'polars'


def value(kind, x=None, t=0):
    v = DataValue()
    if kind == 'text':
        v.text = x
    elif kind == 'number':
        v.number = x
    elif kind == 'price':
        v.price.value, v.price.type = x, t
        v.price.SetInParent()
    elif kind == 'ts':
        v.timestamp.epoch_ms, v.timestamp.zone = x, t
        v.timestamp.SetInParent()
    elif kind == 'null':
        v.null_value = 0
    elif kind == 'bool':
        v.boolean = x
    return v


def response(headers, rows, zstd=True) -> ResponseData:
    table = DataTable(headers=headers)
    for row in rows:
        table.data_table.add().values.extend(row)
    raw = table.SerializeToString()
    r = ResponseData(original_size=len(raw))
    r.compression_description.algo = CompressionAlgo.ZSTD if zstd else CompressionAlgo.NONE
    r.compressed_data = zstandard.ZstdCompressor().compress(raw) if zstd else raw
    return r


QUOTE = ['symbol', 'expiration', 'strike', 'right', 'timestamp', 'bid_size', 'bid', 'flag']


def quote_rows(strike, right, n=3, base=1791552600000):
    return [[value('text', 'SPY'), value('text', '2026-10-09'), value('price', strike, 7), value('text', right),
             value('ts', base + 60000 * i), value('number', -i if i % 2 else i * 1000), value('price', 0, 0) if i == 0
             else value('price', 125 * i, 8), value('bool', i % 2 == 1)] for i in range(n)]


def sdk(responses):
    return ThetaClient._convert_response_stream(_Polars(), responses)


class DecodeTests(unittest.TestCase):
    def same(self, responses, fast_path=True):
        if not fast_path:
            with self.assertRaises(D._Fallback):
                D.decode(responses)
            return
        want, got = sdk(responses), D.decode(responses)
        assert_frame_equal(got, want)
        self.assertEqual(got.schema, want.schema)

    def test_quote_like_messages(self):
        self.same([response(QUOTE, quote_rows(530000, 'CALL')), response(QUOTE, quote_rows(531000, 'PUT'), zstd=False),
                   response(QUOTE, [])])

    def test_nulls_and_utc_and_price_types(self):
        rows = [[value('text', 'a'), value('number', 2 ** 62), value('price', -5, -1), value('ts', 1, TimeZone.UTC)],
                [value('null'), DataValue(), value('price', 2 ** 31 - 1, 19), value('ts', 2, TimeZone.UTC)],
                [value('text', 'é中'), value('number', -(2 ** 63)), value('price', -(2 ** 31), 0), value('null')]]
        self.same([response(['s', 'n', 'p', 't'], rows)])

    def test_extra_values_ignored_and_unknown_fields(self):
        rows = [[value('number', 1), value('text', 'x'), value('number', 9)]]
        self.same([response(['n', 's'], rows)])

    def test_oneof_last_field_wins(self):
        v = value('price', 7, 3)
        v.MergeFrom(value('price', 0, 5))       # 同一 oneof 子消息合并：value 保留，type 改 5
        w = DataValue.FromString(value('text', 'x').SerializeToString() + value('number', 4).SerializeToString())
        self.same([response(['p', 'n'], [[v, w], [value('price', 1, 1), value('number', 3)]])])

    def test_empty_stream(self):
        self.same([])
        self.same([response(QUOTE, [])])

    def test_fallbacks(self):
        self.same([response(['m'], [[value('number', 1)], [value('price', 1, 7)]])], fast_path=False)   # 混类型（SDK 报 TypeError）
        self.same([response(['z'], [[value('null')]])], fast_path=False)                              # 全空列
        self.same([response(['t'], [[value('ts', 1, 0)], [value('ts', 2, 1)]])], fast_path=False)     # 混时区
        self.same([response(['a'], [[value('number', 1)]]), response(['b'], [[value('number', 1)]])], fast_path=False)
        with self.assertRaises(IndexError):    # 值比表头少、price.type 越界：交回 SDK，报同样的错
            sdk([response(['a', 'b'], [[value('number', 1)]])])
        with self.assertRaises(D._Fallback):
            D.decode([response(['a', 'b'], [[value('number', 1)]])])
        with self.assertRaises(D._Fallback):
            D.decode([response(['p'], [[value('price', 1, 20)]])])

    def test_install_only_wraps_real_clients(self):
        fake = object()
        self.assertIs(D.install(fake), fake)
        client = ThetaClient.__new__(ThetaClient)
        client.dataframe_type = 'polars'
        D.install(client)
        responses = [response(QUOTE, quote_rows(530000, 'CALL'))]
        assert_frame_equal(client._convert_response_stream(iter(responses)), sdk(responses))
        utc_mix = [response(['t'], [[value('ts', 1, 0)], [value('ts', 2, 1)]])]     # 交回 SDK 照常出结果
        assert_frame_equal(client._convert_response_stream(iter(utc_mix)), sdk(utc_mix))
        broken = [response(['m'], [[value('number', 1)], [value('price', 1, 7)]])]   # 交回 SDK 照常报错
        with self.assertRaises(TypeError):
            client._convert_response_stream(iter(broken))

    def test_slot_released_once_stream_received(self):
        """收完流就放槽：同一槽号在 with 块还没退出时已能被别人拿到；钩子只生效一次，退出时不重复释放。"""
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp, patch.object(T, 'REQUEST_LOCK', Path(tmp) / 'slot.lock'):
            with T.request_slot(slots=1):
                with self.assertRaises((BlockingIOError, PermissionError)):
                    with T._locked_file(T._slot_path(0), blocking=False):
                        pass
                T._stream_received()
                T._stream_received()
                with T._locked_file(T._slot_path(0), blocking=False):
                    pass
            with T.request_slot(slots=1):       # 没调钩子：照旧在退出时释放
                pass
            with T._locked_file(T._slot_path(0), blocking=False):
                pass

    def test_dropped_stream_is_its_own_kind(self):
        self.assertEqual(T._kind(RuntimeError('StatusCode.UNAVAILABLE Stream removed (End of TCP stream)')), 'dropped')
        self.assertEqual(T._kind(RuntimeError('StatusCode.UNAVAILABLE failed to connect')), 'transient')


if __name__ == '__main__':
    unittest.main()
