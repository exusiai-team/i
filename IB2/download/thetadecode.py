"""ThetaData SDK 响应的快速解码：替换 thetadata 1.0.14 的 ThetaClient._convert_response_stream，输出逐值、逐类型、逐行序相同。

SDK 原实现对每个值做 HasField 判型、对每个时间戳建 datetime 再 astimezone，分钟报价单核约 3.5–3.9 万行/秒；
而且边收边解：gRPC 同步流只在消费方取下一条时才收下一条，解码慢就把 HTTP/2 窗口占住，服务端发不出去，流拖得更长、更容易被断。
这里先把整条流收完（只取 ResponseData），再用 numba 一次扫完 protobuf 线格式，按列建 Arrow 数组。

线格式（_proto/endpoints_pb2）：DataTable{1 headers: string*, 2 data_table: DataValueList*}，DataValueList{1 values: DataValue*}，
DataValue oneof{1 text, 2 number int64, 3 price{1 value int32, 2 type int32}, 4 timestamp{1 epoch_ms uint64, 2 zone enum},
5 null_value, 6 boolean}；TimeZone NEW_YORK=0、UTC=1。
解析规则照 protobuf：同一 oneof 字段重复出现时子消息合并、标量后者覆盖，换成别的 oneof 字段就清空；线类型不符的字段当未知字段跳过。
遇到 SDK 会报错或类型推断依赖 Python 列表的情形（同一列混了几种值、全空列、表头不一致、price.type 越界、非法 UTF-8 等），
整条流交回 SDK 原实现处理，结果与报错都和原来一样。
"""
from __future__ import annotations

import sys

import numpy as np
import polars as pl
import pyarrow as pa

try:
    from numba import njit
except ImportError:                             # 没装 numba：install() 不替换，照用 SDK 原解码
    njit = None
    print('thetadecode: 未安装 numba（pip install numba），沿用 SDK 逐值解码', file=sys.stderr)
    _jit = lambda **_: (lambda f: f)  # noqa: E731
else:
    _jit = lambda **kw: njit(nogil=True, **kw)   # 不占 GIL：EOD 在网络线程里解码时，另一条线程照常收流

NULL, TEXT, NUMBER, PRICE, TIMESTAMP, NULL_VALUE, BOOLEAN = range(7)
# 与 thetadata.client.PRICE_TYPE_FACTORS 相同；numpy 负下标与 Python 列表一样从尾部取，-20..19 都与 SDK 一致。
FACTORS = np.array([0.0, 1e-9, 1e-8, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2, 1e-1,
                    1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0, 1000000.0, 10000000.0, 100000000.0, 1000000000.0])


@_jit(cache=True, inline='always')
def _varint(buf, i, end):
    """返回 (值 uint64, 下一位置)；越界或超过 10 字节返回位置 -1。"""
    result = np.uint64(0)
    shift = np.uint64(0)
    while i < end:
        b = buf[i]
        i += 1
        result |= np.uint64(b & 0x7F) << shift
        if b < 0x80:
            return result, i
        shift += np.uint64(7)
        if shift >= np.uint64(70):
            return result, -1
    return result, -1


@_jit(cache=True, inline='always')
def _skip(buf, i, end, wt):
    if wt == 0:
        return _varint(buf, i, end)[1]
    if wt == 1:
        i += 8
    elif wt == 5:
        i += 4
    elif wt == 2:
        n, i = _varint(buf, i, end)
        if i < 0:
            return -1
        i += np.int64(n)
    else:
        return -1
    return i if i <= end else -1


@_jit(cache=True, inline='always')
def _int32(v):
    """int32 字段：varint 取低 32 位按补码解释（与 protobuf 解析器相同）。"""
    low = np.int64(v & np.uint64(0xFFFFFFFF))
    return low - 0x100000000 if low >= 0x80000000 else low


@_jit(cache=True)
def _tables(buf, starts, ends, nhdr, nrow, hdr_s, hdr_e, row_s, row_e, fill):
    """逐条 DataTable 扫顶层字段。fill=False 只计数（nhdr、nrow），fill=True 按 nhdr、nrow 的前缀和写各表头、各行的字节区间。"""
    h = r = 0
    for m in range(len(starts)):
        i, end = starts[m], ends[m]
        while i < end:
            key, i = _varint(buf, i, end)
            if i < 0:
                return False
            field, wt = key >> np.uint64(3), key & np.uint64(7)
            if wt == 2 and (field == 1 or field == 2):
                n, i = _varint(buf, i, end)
                if i < 0 or i + np.int64(n) > end:
                    return False
                if field == 1:
                    if fill:
                        hdr_s[h], hdr_e[h] = i, i + np.int64(n)
                        h += 1
                    else:
                        nhdr[m] += 1
                else:
                    if fill:
                        row_s[r], row_e[r] = i, i + np.int64(n)
                        r += 1
                    else:
                        nrow[m] += 1
                i += np.int64(n)
            else:
                i = _skip(buf, i, end, wt)
                if i < 0:
                    return False
    return True


@_jit(cache=True)
def _values(buf, row_s, row_e, ncols, kind, num, aux):
    """逐行解 DataValueList 的前 ncols 个值（SDK 只按表头个数取，多出的忽略；不够则 SDK 报 IndexError，这里返回 False）。
    数组按列存（[列, 行]），每格 13 字节：kind uint8；num int64 = number / price.value / epoch_ms / boolean / text 起点；
    aux int32 = price.type / zone / text 长度。原来 text 另占两个 int64，每格 33 字节，139 万行 1m 报价解码峰值 +1.3 GB。"""
    for r in range(len(row_s)):
        i, end = row_s[r], row_e[r]
        c = 0
        while i < end:
            key, i = _varint(buf, i, end)
            if i < 0:
                return False
            if key != np.uint64(10):            # 不是 field 1 / 长度前缀
                i = _skip(buf, i, end, key & np.uint64(7))
                if i < 0:
                    return False
                continue
            n, i = _varint(buf, i, end)
            j, stop = i, i + np.int64(n)
            if j < 0 or stop > end:
                return False
            i = stop
            if c >= ncols:
                c += 1
                continue
            k = NULL
            v = np.int64(0)
            a = np.int64(0)
            while j < stop:
                key, j = _varint(buf, j, stop)
                if j < 0:
                    return False
                field, wt = key >> np.uint64(3), key & np.uint64(7)
                if field == 1 and wt == 2:
                    n, j = _varint(buf, j, stop)
                    if j < 0 or j + np.int64(n) > stop:
                        return False
                    k, v, a = TEXT, j, np.int64(n)
                    j += np.int64(n)
                elif (field == 2 or field == 5 or field == 6) and wt == 0:
                    x, j = _varint(buf, j, stop)
                    if j < 0:
                        return False
                    if field == 2:
                        k, v = NUMBER, np.int64(x)
                    elif field == 5:
                        k = NULL_VALUE
                    else:
                        k, v = BOOLEAN, np.int64(x != np.uint64(0))
                elif (field == 3 or field == 4) and wt == 2:
                    n, j = _varint(buf, j, stop)
                    if j < 0 or j + np.int64(n) > stop:
                        return False
                    sub = PRICE if field == 3 else TIMESTAMP
                    if k != sub:                 # 换了 oneof 字段：子消息从默认值开始；同一字段重复出现则合并
                        k, v, a = sub, np.int64(0), np.int64(0)
                    q, qend = j, j + np.int64(n)
                    j = qend
                    while q < qend:
                        key, q = _varint(buf, q, qend)
                        if q < 0:
                            return False
                        f2, w2 = key >> np.uint64(3), key & np.uint64(7)
                        if (f2 == 1 or f2 == 2) and w2 == 0:
                            x, q = _varint(buf, q, qend)
                            if q < 0:
                                return False
                            if f2 == 1:
                                if sub == PRICE:
                                    v = _int32(x)
                                elif x > np.uint64(0x7FFFFFFFFFFFFFFF):
                                    return False  # epoch_ms 超出 int64：交给 SDK
                                else:
                                    v = np.int64(x)
                            else:
                                a = _int32(x)     # price.type 是 int32；zone 是 enum，同样按 int32 读
                        else:
                            q = _skip(buf, q, qend, w2)
                            if q < 0:
                                return False
                else:
                    j = _skip(buf, j, stop, wt)
                    if j < 0:
                        return False
            kind[c, r], num[c, r], aux[c, r] = k, v, a
            c += 1
        if c < ncols:
            return False
    return True


@_jit(cache=True)
def _gather(buf, s, e, ok):
    """把一列文本的字节拼成 Arrow 的 (offsets, data)；ok=False 的行长度为 0。"""
    offsets = np.zeros(len(s) + 1, np.int64)
    for r in range(len(s)):
        offsets[r + 1] = offsets[r] + (e[r] - s[r] if ok[r] else 0)
    data = np.empty(offsets[-1], np.uint8)
    for r in range(len(s)):
        if ok[r]:
            data[offsets[r]:offsets[r + 1]] = buf[s[r]:e[r]]
    return offsets, data


class _Fallback(Exception):
    pass


def _column(name, buf, kind, num, aux) -> pl.Series:
    present = np.isin(kind, (TEXT, NUMBER, PRICE, TIMESTAMP, BOOLEAN))
    kinds = np.unique(kind[present])
    if len(kinds) != 1:
        raise _Fallback                         # 全空列（SDK 得到 Null 类型）或一列混了几种值：类型推断交给 SDK
    k, n = kinds[0], len(kind)
    mask = None if present.all() else ~present
    if k == TEXT:
        offsets, data = _gather(buf, num, num + aux, present)
        validity = None if mask is None else pa.py_buffer(np.packbits(present, bitorder='little'))
        arr = pa.LargeStringArray.from_buffers(n, pa.py_buffer(offsets), pa.py_buffer(data), validity)
        try:
            arr.validate(full=True)             # protobuf 解析器拒绝非法 UTF-8，SDK 会报错
        except pa.ArrowInvalid:
            raise _Fallback from None
    elif k == NUMBER:
        arr = pa.array(num, mask=mask)
    elif k == BOOLEAN:
        arr = pa.array(num.astype(bool), mask=mask)
    elif k == PRICE:
        types = aux[present]
        if ((types < -len(FACTORS)) | (types >= len(FACTORS))).any():
            raise _Fallback                     # SDK 在这里报 IndexError
        with np.errstate(invalid='ignore'):
            values = np.where(aux == 0, np.nan, num.astype(np.float64) * FACTORS[np.clip(aux, -len(FACTORS), len(FACTORS) - 1)])
        arr = pa.array(values, mask=mask)
    else:
        zones = np.unique(aux[present] == 0)
        if len(zones) != 1:
            raise _Fallback                     # 一列里既有纽约又有 UTC
        series = pl.Series(name, pa.array(num, mask=mask)).cast(pl.Datetime('ms')).dt.replace_time_zone('UTC')
        return series.dt.convert_time_zone('America/New_York') if zones[0] else series
    return pl.Series(name, arr)


def decode(responses) -> pl.DataFrame:
    """ResponseData 列表 → 与 SDK polars 输出相同的 DataFrame；需要交回 SDK 时抛 _Fallback。"""
    import zstandard
    from thetadata._proto.endpoints_pb2 import CompressionAlgo
    decompressor = zstandard.ZstdDecompressor()
    chunks = []
    for response in responses:
        algo = response.compression_description.algo
        if algo == CompressionAlgo.ZSTD:
            chunks.append(decompressor.decompress(response.compressed_data))
        elif algo == CompressionAlgo.NONE:
            chunks.append(response.compressed_data)
        else:
            raise _Fallback                     # SDK 报 NotImplementedError
    sizes = np.fromiter(map(len, chunks), np.int64, len(chunks))
    ends = np.cumsum(sizes)
    starts = ends - sizes
    buf = np.frombuffer(b''.join(chunks), np.uint8)
    del chunks                                  # 解压分块已拼进 buf，不留第二份
    nhdr, nrow = np.zeros(len(sizes), np.int64), np.zeros(len(sizes), np.int64)
    empty = np.empty(0, np.int64)
    if not _tables(buf, starts, ends, nhdr, nrow, empty, empty, empty, empty, False):
        raise _Fallback
    hdr_s, hdr_e = np.empty(nhdr.sum(), np.int64), np.empty(nhdr.sum(), np.int64)
    row_s, row_e = np.empty(nrow.sum(), np.int64), np.empty(nrow.sum(), np.int64)
    _tables(buf, starts, ends, nhdr, nrow, hdr_s, hdr_e, row_s, row_e, True)
    # SDK 按每行的表头逐个 append：只有带行的表决定列；各表表头必须相同、不重复，否则交给 SDK。
    hdr_at = np.concatenate([[0], np.cumsum(nhdr)])
    headers = None
    for m in np.flatnonzero(nrow):                # 只切表头字节，不把整个缓冲 tobytes() 复制一份
        names = tuple(buf[hdr_s[h]:hdr_e[h]].tobytes() for h in range(hdr_at[m], hdr_at[m + 1]))
        if headers is None:
            headers = names
        elif names != headers:
            raise _Fallback
    if headers is None:
        return pl.DataFrame({})
    try:
        names = [h.decode('utf-8') for h in headers]
    except UnicodeDecodeError:
        raise _Fallback from None
    if not names or len(set(names)) != len(names):
        raise _Fallback
    shape = (len(names), len(row_s))
    kind, num, aux = np.zeros(shape, np.uint8), np.zeros(shape, np.int64), np.zeros(shape, np.int32)
    if not _values(buf, row_s, row_e, len(names), kind, num, aux):
        raise _Fallback
    return pl.DataFrame([_column(name, buf, kind[c], num[c], aux[c]) for c, name in enumerate(names)])


def install(client, received=None):
    """给 client 实例换上快速解码（polars 模式）；只改这个实例，SDK 类本身不动。
    received：收完整条流、解码之前调用（thetadl 用它提前放请求槽）。"""
    original = getattr(type(client), '_convert_response_stream', None)
    if original is None or njit is None:        # 单测里的替身 client；没装 numba
        return client

    def convert(response_stream):
        responses = list(response_stream)       # 先收完整条流，不让解码占着 HTTP/2 窗口
        if received is not None:
            received()
        if client.dataframe_type != 'polars':
            return original(client, responses)
        try:
            return decode(responses)
        except _Fallback:
            return original(client, responses)
    client._convert_response_stream = convert
    return client
