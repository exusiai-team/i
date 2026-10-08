"""Is draining the option EOD stream client-CPU bound or network bound? Compare SDK channel vs tuned channel options."""
import sys
import time
from datetime import date
from pathlib import Path

import grpc

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "download"))
import thetadl as T
from thetadata._proto.v3grpc import endpoints_pb2, endpoints_pb2_grpc
from thetadata._proto.endpoints_pb2 import ContractSpec

client = T.make_client()
target = f'{client.mdds_host}:{client.mdds_port}'
CHANNELS = {
    'sdk': client.stub,
    'tuned': endpoints_pb2_grpc.BetaThetaTerminalStub(grpc.secure_channel(target, grpc.ssl_channel_credentials(), options=[
        ('grpc.max_receive_message_length', -1), ('grpc.http2.lookahead_bytes', 64 << 20),
        ('grpc.http2.bdp_probe', 1), ('grpc.http2.max_frame_size', (1 << 24) - 1)])),
}


def request(a, b):
    qi = endpoints_pb2.QueryInfo(auth_token=client.auth_token, email_hint=client.email, query_parameters={'client': 'python'})
    q = endpoints_pb2.OptionHistoryEodRequestQuery(contract_spec=ContractSpec(symbol='QQQ', expiration='*', strike='*', right='both'))
    q.start_date, q.end_date, q.max_dte = a.isoformat(), b.isoformat(), 60
    return endpoints_pb2.OptionHistoryEodRequest(query_info=qi, params=q)


with T.SingleSession():
    for rnd in range(2):
        for name in (('sdk', 'tuned') if rnd % 2 == 0 else ('tuned', 'sdk')):
            with T.request_slot():
                w0, c0 = time.monotonic(), time.process_time()
                n = size = 0
                first = None
                for m in CHANNELS[name].GetOptionHistoryEod(request(date(2026, 8, 3), date(2026, 8, 7))):
                    if first is None:
                        first = time.monotonic() - w0
                    n += 1
                    size += len(m.compressed_data)
                wall, cpu = time.monotonic() - w0, time.process_time() - c0
            print(f'{name} round={rnd} first={first:.2f}s wall={wall:.2f}s cpu={cpu:.2f}s msgs={n} MB={size / 1e6:.1f} '
                  f'MB/s(after first)={size / 1e6 / (wall - first):.2f}', flush=True)
