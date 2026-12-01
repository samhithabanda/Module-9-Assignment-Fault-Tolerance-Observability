"""Drive the lab scenario against the running services:

  1. Baseline   - successful Checkout -> Payment requests
  2. Failure    - inject a Payment delay longer than Checkout's timeout
  3. Recovery   - remove the delay, requests succeed again

Usage: python3 demo.py [baseline|failure|recovery]   (both services must already be running)
"""
import json
import sys
import time
import urllib.error
import urllib.request

import trace

CHECKOUT = "http://127.0.0.1:8001"
PAYMENT = "http://127.0.0.1:8002"


def http(method, url, body=None, request_id=None, timeout=10):
    headers = {"Content-Type": "application/json"}
    if request_id:
        headers["X-Request-ID"] = request_id
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def checkout(request_id):
    t = time.perf_counter()
    status, body = http("POST", f"{CHECKOUT}/checkout", {"item": "keyboard", "amount": 49.99}, request_id)
    ms = (time.perf_counter() - t) * 1000
    print(f"  {request_id:<14} -> HTTP {status}  {ms:7.1f} ms  {body.get('status')}"
          + (f"  ({body['error']})" if "error" in body else ""))
    return status


def show_metrics(label):
    _, m = http("GET", f"{CHECKOUT}/metrics")
    c = m["checkout"]
    print(f"\n  [checkout /metrics after {label}]")
    print(f"    total={c['requests_total']} success={c['requests_success']} failure={c['requests_failure']} "
          f"reasons={c['failure_reasons']}")
    print(f"    error_rate(all)={c['error_rate']}  error_rate(last {c['recent_window']['size']})="
          f"{c['recent_window']['error_rate']}")
    print(f"    latency avg={c['latency_ms']['avg']}ms p95={c['latency_ms']['p95']}ms "
          f"max={c['latency_ms']['max']}ms  recent_avg={c['recent_window']['avg_latency_ms']}ms")


def banner(text):
    print("\n" + "=" * 78 + f"\n{text}\n" + "=" * 78)


def phase_baseline():
    banner("PHASE 1: BASELINE - successful Checkout -> Payment requests")
    for i in range(1, 6):
        checkout(f"req-ok-{i}")
    show_metrics("baseline")
    print("\n  Trace of req-ok-1 across both services:")
    trace.trace("req-ok-1")


def phase_failure(with_trace=True):
    banner("PHASE 2: FAILURE - Payment delay 5s > Checkout timeout 2s")
    print("  ", http("POST", f"{PAYMENT}/admin/delay", {"seconds": 5}))
    for i in range(1, 4):
        checkout(f"req-slow-{i}")
    status, _ = http("GET", f"{CHECKOUT}/health")
    print(f"\n  Checkout /health while Payment is slow -> HTTP {status} (service still running)")
    show_metrics("failure")
    time.sleep(3.5)  # let Payment finish its delayed work so its log lines are written
    if with_trace:
        print("\n  Trace of req-slow-1 across both services:")
        trace.trace("req-slow-1")


def phase_recovery():
    banner("PHASE 3: RECOVERY - Payment delay removed")
    print("  ", http("POST", f"{PAYMENT}/admin/delay", {"seconds": 0}))
    for i in range(1, 11):
        checkout(f"req-recover-{i}")
    show_metrics("recovery")

    _, pm = http("GET", f"{PAYMENT}/metrics")
    print(f"\n  [payment /metrics] total={pm['requests_total']} success={pm['requests_success']} "
          f"failure={pm['requests_failure']} reasons={pm['failure_reasons']} delay={pm['delay_seconds']}s")


if __name__ == "__main__":
    # Optional argument runs a single phase: baseline | failure | recovery
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    if phase in ("all", "baseline"):
        phase_baseline()
    if phase in ("all", "failure"):
        phase_failure(with_trace=(phase == "all"))
    if phase in ("all", "recovery"):
        phase_recovery()
