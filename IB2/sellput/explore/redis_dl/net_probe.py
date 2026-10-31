"""只收不解码：量 QQQ 1m NBBO dte10 单日请求的首包、字节、吞吐；比较串行与两路并发（各自独立 channel / 共用 channel）。
python sellput/explore/redis_dl/net_probe.py serial|par-sep|par-shared [日期 ...]   （在 IB2 目录运行）
"""
import os
import sys
import threading
import time
from datetime import date
from pathlib import Path

os.environ.setdefault('THETADATA_TIER', 'value')
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'download'))
import grpc  # noqa: E402
import thetadl as T  # noqa: E402
from thetadata._proto.v3grpc import endpoints_pb2 as pb, endpoints_pb2_grpc as pbg  # noqa: E402
from thetadata.client import ContractSpec  # noqa: E402

DTE = int(os.environ.get('PROBE_DTE', '2'))


def request(client, d):
    qi = pb.QueryInfo(auth_token=client.auth_token, email_hint=client.email, query_parameters={'client': 'python'})
    q = pb.OptionHistoryQuoteRequestQuery(contract_spec=ContractSpec(symbol='QQQ', expiration='*', strike='*', right='both'))
    q.interval, q.date, q.start_time, q.end_time, q.max_dte = '1m', d.isoformat(), '09:30:00', '16:00:00', DTE
    return pb.OptionHistoryQuoteRequest(query_info=qi, params=q)


def stub_of(client):
    return pbg.BetaThetaTerminalStub(grpc.secure_channel(f'{client.mdds_host}:{client.mdds_port}', grpc.ssl_channel_credentials()))


def run(stub, client, d, out):
    t0 = time.perf_counter()
    first, n, size = None, 0, 0
    for r in stub.GetOptionHistoryQuote(request(client, d)):
        if first is None:
            first = time.perf_counter() - t0
        n += 1
        size += len(r.compressed_data)
    t = time.perf_counter() - t0
    out.append((d, first, t, n, size))
    print(f'{d} ttfb={first:.2f}s total={t:.1f}s msgs={n} {size / 1e6:.1f}MB {size / 1e6 / (t - first):.2f}MB/s', flush=True)


def main():
    mode, days = sys.argv[1], [date.fromisoformat(s) for s in sys.argv[2:]] or [date(2026, 10, 20), date(2026, 10, 21)]
    with T.SingleSession():
        client = T.make_client('value')
        out = []
        t0 = time.perf_counter()
        if mode == 'serial':
            stub = stub_of(client)
            for d in days:
                run(stub, client, d, out)
        else:
            shared = stub_of(client)
            threads = [threading.Thread(target=run, args=(shared if mode == 'par-shared' else stub_of(client), client, d, out))
                       for d in days]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
        wall = time.perf_counter() - t0
        size = sum(o[4] for o in out)
        print(f'{mode}: wall {wall:.1f}s  {size / 1e6:.1f}MB  aggregate {size / 1e6 / wall:.2f}MB/s')


if __name__ == '__main__':
    main()
