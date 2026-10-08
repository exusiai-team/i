"""Capture one real option EOD gRPC stream: drain time vs SDK decode time; save raw messages for offline decoder work."""
import pickle
import sys
import time
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "download"))
import thetadl as T
from thetadata._proto.v3grpc import endpoints_pb2
from thetadata._proto.endpoints_pb2 import ContractSpec

client = T.make_client()
results = {}
with T.SingleSession():
    for label, a, b in [('week', date(2026, 8, 3), date(2026, 8, 7)), ('month', date(2026, 7, 1), date(2026, 7, 31))]:
        qi = endpoints_pb2.QueryInfo(auth_token=client.auth_token, email_hint=client.email, query_parameters={'client': 'python'})
        spec = ContractSpec(symbol='QQQ', expiration='*', strike='*', right='both')
        q = endpoints_pb2.OptionHistoryEodRequestQuery(contract_spec=spec)
        q.start_date, q.end_date, q.max_dte = a.isoformat(), b.isoformat(), 60
        req = endpoints_pb2.OptionHistoryEodRequest(query_info=qi, params=q)
        with T.request_slot():
            t0 = time.monotonic()
            stream = client.stub.GetOptionHistoryEod(req)
            first = None
            msgs = []
            for m in stream:
                if first is None:
                    first = time.monotonic() - t0
                msgs.append(m)
            drain = time.monotonic() - t0
        t1 = time.monotonic()
        df = client._convert_response_stream(msgs)
        decode = time.monotonic() - t1
        raw = [m.SerializeToString() for m in msgs]
        results[label] = dict(first_msg=first, drain=drain, sdk_decode=decode, rows=df.height, msgs=len(msgs),
                              wire_bytes=sum(map(len, raw)), orig=sum(m.original_size for m in msgs))
        print(label, results[label], flush=True)
        (HERE / f'raw_{label}.pkl').write_bytes(pickle.dumps(raw))
        df.write_parquet(HERE / f'sdk_{label}.parquet')
        # same request through the public SDK method (stream + decode interleaved)
        with T.request_slot():
            t2 = time.monotonic()
            df2 = client.option_history_eod(start_date=a, end_date=b, symbol='QQQ', expiration='*', max_dte=60)
            print(label, 'sdk_public_total', time.monotonic() - t2, df2.height, flush=True)
