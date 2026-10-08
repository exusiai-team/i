"""Rejected experiment (kept for reproducibility): drain the gRPC stream inside the request slot, decode after release.

Vectorized decode equals SDK 1.0.11 _convert_response_stream value-for-value (see decode_proto.py), ~1.6-2.3x less
CPU, but live paired probes (slot_hold_probe.py, live_ab2.json) showed no measurable slot-hold or wall-time gain:
the SDK's inline decode already overlaps network waits. Not merged into IB2/thetadl.py.
"""
from __future__ import annotations

import copy
import gc
import operator
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import polars as pl

COLUMNS = {
    'option-eod': ('created', 'expiration', 'strike', 'right', 'bid', 'ask', 'close', 'volume', 'bid_size', 'ask_size'),
    'stock-eod': ('created', 'open', 'high', 'low', 'close', 'volume'),
}


class Drained(list):
    """Raw SDK response: [(compression algo, bytes), ...], not decoded yet."""


def _drain(stream) -> Drained:
    return Drained((r.compression_description.algo, r.compressed_data) for r in stream)


def raw_view(client):
    """Shallow copy sharing session and gRPC channel whose request methods return Drained."""
    view = copy.copy(client)
    view._convert_response_stream = _drain
    return view


def _sdk_decode(chunks) -> pl.DataFrame:
    from thetadata import ThetaClient
    from thetadata._proto.endpoints_pb2 import CompressionDescription, ResponseData
    sdk = ThetaClient.__new__(ThetaClient)
    sdk.dataframe_type = 'polars'
    return sdk._convert_response_stream(
        ResponseData(compressed_data=data, compression_description=CompressionDescription(algo=algo)) for algo, data in chunks)


def _sdk_cell(cell):
    from thetadata.client import PRICE_TYPE_FACTORS
    from thetadata._proto.endpoints_pb2 import TimeZone
    kind = cell.WhichOneof('data_type')
    if kind in ('text', 'number', 'boolean'):
        return getattr(cell, kind)
    if kind == 'price':
        return cell.price.value * PRICE_TYPE_FACTORS[cell.price.type] if cell.price.type else float('nan')
    if kind == 'timestamp':
        utc = datetime.fromtimestamp(cell.timestamp.epoch_ms / 1000, tz=ZoneInfo('UTC'))
        return utc.astimezone(ZoneInfo('America/New_York')) if cell.timestamp.zone == TimeZone.NEW_YORK else utc
    return None


def _column(name, cells):
    from thetadata.client import PRICE_TYPE_FACTORS
    from thetadata._proto.endpoints_pb2 import TimeZone
    kinds = {c.WhichOneof('data_type') for c in cells}
    kind = kinds.pop() if len(kinds) == 1 else None
    if kind in ('text', 'number', 'boolean'):
        return pl.Series(name, [getattr(c, kind) for c in cells])
    if kind == 'price':
        prices = [c.price for c in cells]
        types = pl.Series([p.type for p in prices], dtype=pl.Int64)
        if types.len() and (types.min() < 0 or types.max() >= len(PRICE_TYPE_FACTORS)):
            return None
        values = pl.Series([p.value for p in prices], dtype=pl.Int64).cast(pl.Float64)
        scaled = values * pl.Series(PRICE_TYPE_FACTORS, dtype=pl.Float64).gather(types)
        return pl.select(pl.when(types != 0).then(scaled).otherwise(float('nan')).alias(name)).to_series()
    if kind == 'timestamp':
        stamps = [c.timestamp for c in cells]
        zones = {t.zone for t in stamps}
        if len(zones) != 1:
            return None
        tz = 'America/New_York' if zones.pop() == TimeZone.NEW_YORK else 'UTC'
        ms = pl.Series(name, [t.epoch_ms for t in stamps], dtype=pl.Int64)
        return ms.cast(pl.Datetime('ms', 'UTC')).dt.convert_time_zone(tz)
    return None


@contextmanager
def _gc_paused():
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def decode_chunks(chunks, columns=None) -> pl.DataFrame:
    with _gc_paused():
        return _decode_chunks(chunks, columns)


def _decode_chunks(chunks, columns):
    import zstandard
    from thetadata._proto.endpoints_pb2 import CompressionAlgo, DataTable
    if not chunks:
        return pl.DataFrame()
    unpack, zstd, none = zstandard.ZstdDecompressor().decompress, CompressionAlgo.ZSTD, CompressionAlgo.NONE
    blobs = []
    for algo, data in chunks:
        if algo == zstd:
            blobs.append(unpack(data))
        elif algo == none:
            blobs.append(data)
        else:
            raise NotImplementedError(algo)
    first = DataTable()
    first.ParseFromString(blobs[0])
    headers = list(first.headers)
    # Parsing concatenated messages merges them: repeated fields append, one C-level parse for all rows.
    table = DataTable()
    table.ParseFromString(b''.join(blobs))
    if len(set(headers)) != len(headers) or list(table.headers) != headers * len(blobs):
        frame = _sdk_decode(chunks)
        return frame.select([h for h in frame.columns if columns is None or h in columns])
    wanted = [(i, name) for i, name in enumerate(headers) if columns is None or name in columns]
    if not table.data_table or not wanted:
        return pl.DataFrame()
    getter = operator.itemgetter(*(i for i, _ in wanted))
    picked = [getter(r.values) for r in table.data_table]
    cells_by_column = zip(*picked) if len(wanted) > 1 else [picked]
    series = []
    for (_, name), cells in zip(wanted, cells_by_column):
        s = _column(name, cells)
        if s is None:
            s = pl.Series(name, [_sdk_cell(c) for c in cells])
            if isinstance(s.dtype, pl.Datetime):
                s = s.dt.cast_time_unit('ms')
        series.append(s)
    return pl.DataFrame(series)
