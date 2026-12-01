# Observability Lab: Checkout → Payment

Two small Python HTTP services. Checkout calls Payment for every order. Both services write structured JSON logs, keep request metrics, and pass a shared `X-Request-ID` header so one request can be followed through both services. The lab adds a delay to Payment that is longer than Checkout's timeout, checks that the failure shows up in the logs, metrics and trace, and then removes the delay.

Only the Python standard library is used (Python 3.8+), so there is nothing to install.

## Files

| File | Purpose |
|---|---|
| `checkout_service.py` | Checkout Service on port **8001**: `POST /checkout`, `GET /metrics`, `GET /health` |
| `payment_service.py` | Payment Service on port **8002**: `POST /pay`, `GET /metrics`, `GET /health`, `POST /admin/delay` |
| `common.py` | Shared JSON logger and `Metrics` class (counts, error rate, latency avg/p50/p95/max, recent window) |
| `trace.py` | `python3 trace.py <request_id>` merges both services' logs for one request ID |
| `demo.py` | Runs the three phases (baseline, failure, recovery) against the running services. Pass `baseline`, `failure` or `recovery` to run just one |
| `run_demo.sh` | Starts both services, runs `demo.py`, saves everything to `evidence/`, then stops the services |
| `evidence/` | Captured output from a real run: `demo_output.txt`, `checkout.log`, `payment.log` |
| `screenshots/` | Terminal screenshots of each phase, the trace, the error logs and the final metrics |

## Architecture

```
                      X-Request-ID: req-123                X-Request-ID: req-123
 ┌────────┐  POST /checkout   ┌────────────────────┐  POST /pay  ┌────────────────────┐
 │ Client │ ────────────────► │  Checkout Service  │ ──────────► │  Payment Service   │
 │ (curl/ │ ◄──────────────── │  :8001             │ ◄────────── │  :8002             │
 │  demo) │  200 / 504 / 502  │  timeout = 2.0s    │   200       │  optional delay    │
 └────────┘                   └─────────┬──────────┘             └─────────┬──────────┘
                                        │                                  │
                            logs/checkout.log                    logs/payment.log
                            GET /metrics                         GET /metrics
                                        │                                  │
                                        └──────────► trace.py ◄────────────┘
                                          (joins both logs by request_id)
```

- **Request logs:** one JSON line per event (`checkout_received`, `payment_call_started`, `payment_call_succeeded`/`payment_call_failed`, `checkout_completed`/`checkout_failed`, `payment_received`, `injected_delay`, `payment_completed`). Each line is printed to stdout and appended to `logs/<service>.log`.
- **Latency:** `latency_ms` is written on every completion log line and summarised in `/metrics` as avg, p50, p95 and max.
- **Success/failure counts:** `/metrics` shows `requests_total`, `requests_success`, `requests_failure`, `failure_reasons` and `error_rate`. It also shows a **recent window** of the last 10 requests, so a recovery is visible even though the all-time numbers still include the earlier failures.
- **Trace ID:** Checkout reuses the caller's `X-Request-ID`, or creates a UUID if there isn't one. It forwards the ID to Payment and returns it in the response header and body.

## Running the services

You need two terminals, run from this folder.

```bash
# Terminal 1
python3 payment_service.py

# Terminal 2
python3 checkout_service.py
```

Configuration (environment variables): `PAYMENT_TIMEOUT_SECONDS` (Checkout, default `2.0`), `PAYMENT_DELAY_SECONDS` (Payment start-up delay, default `0`), `CHECKOUT_PORT`, `PAYMENT_PORT`, `PAYMENT_URL`.

Manual requests:

```bash
# A successful checkout
curl -s -X POST localhost:8001/checkout -H 'X-Request-ID: demo-1' -d '{"item":"keyboard","amount":49.99}'

# Turn on the failure: Payment sleeps 5s, which is longer than Checkout's 2s timeout
curl -s -X POST localhost:8002/admin/delay -d '{"seconds":5}'
curl -s -X POST localhost:8001/checkout -H 'X-Request-ID: demo-2' -d '{}'

# Follow the failed request through both services
python3 trace.py demo-2

# Recover
curl -s -X POST localhost:8002/admin/delay -d '{"seconds":0}'

# Metrics
curl -s localhost:8001/metrics
curl -s localhost:8002/metrics
```

To run the whole scenario with one command and save the evidence:

```bash
./run_demo.sh
```

## Evidence

Each section has a **screenshot** from a live Terminal session, followed by the same output as text. The full log files are in [`evidence/`](evidence/), and all the screenshots are in [`screenshots/`](screenshots/).

The screenshots and the text come from two separate runs of the same scenario, so their timestamps, order IDs and exact latencies differ. The results are the same in both.

The screenshots were taken by starting both services and then running each phase separately with `python3 demo.py baseline`, `python3 demo.py failure` and `python3 demo.py recovery`. The text output comes from `./run_demo.sh`.

### 1. Successful request (Checkout → Payment)

![Baseline: five successful checkouts, metrics with 0 errors, and the trace of req-ok-1 across both services](screenshots/01-baseline-success.png)

```
PHASE 1: BASELINE - successful Checkout -> Payment requests
  req-ok-1       -> HTTP 200     15.3 ms  confirmed
  req-ok-2       -> HTTP 200      1.2 ms  confirmed
  req-ok-3       -> HTTP 200      0.9 ms  confirmed
  req-ok-4       -> HTTP 200      0.8 ms  confirmed
  req-ok-5       -> HTTP 200      0.9 ms  confirmed

  [checkout /metrics after baseline]
    total=5 success=5 failure=0 reasons={}
    error_rate(all)=0.0  error_rate(last 5)=0.0
    latency avg=1.2ms p95=3.9ms max=3.9ms  recent_avg=1.2ms
```

Trace of `req-ok-1`. The same ID appears in both services:

```
02:57:53.060  checkout INFO  checkout_received       {"order_id": "ord_d7d37bde", "amount": 49.99}
02:57:53.060  checkout INFO  payment_call_started    {"url": "http://127.0.0.1:8002/pay", "timeout_s": 2.0}
02:57:53.063  payment  INFO  payment_received        {"order_id": "ord_d7d37bde", "amount": 49.99}
02:57:53.063  payment  INFO  payment_completed       {"status": 200, "latency_ms": 0.1}
02:57:53.064  checkout INFO  payment_call_succeeded  {"status": 200, "latency_ms": 3.6}
02:57:53.064  checkout INFO  checkout_completed      {"order_id": "ord_d7d37bde", "status": 200, "latency_ms": 3.9}
```

### 2. Timeout failure (Payment delay 5s > Checkout timeout 2s)

![Failure: three checkouts return HTTP 504 after about 2s, /health still returns 200, error rate rises to 0.375](screenshots/02-failure-timeout.png)

```
PHASE 2: FAILURE - Payment delay 5s > Checkout timeout 2s
   (200, {'delay_seconds': 5.0})
  req-slow-1     -> HTTP 504   2003.7 ms  failed  (payment service did not respond within 2.0s)
  req-slow-2     -> HTTP 504   2004.3 ms  failed  (payment service did not respond within 2.0s)
  req-slow-3     -> HTTP 504   2004.5 ms  failed  (payment service did not respond within 2.0s)

  Checkout /health while Payment is slow -> HTTP 200 (service still running)
```

- **Checkout detects the timeout.** Each request stops after about 2.0s and returns `504 Gateway Timeout` with a clear error. Checkout does not wait the full 5s.
- **The service keeps running.** `/health` returns 200 during the failure, and Checkout serves the recovery requests afterwards without a restart.

#### Logs showing the failed request

![grep ERROR logs/checkout.log shows payment_call_failed and checkout_failed with reason timeout for each req-slow request](screenshots/04-checkout-error-logs.png)

Raw lines from `evidence/checkout.log`:

```text
{"ts": "2026-12-01T02:57:55.070+00:00", "service": "checkout", "level": "ERROR", "event": "payment_call_failed", "request_id": "req-slow-1", "reason": "timeout", "error": "payment service did not respond within 2.0s", "latency_ms": 2001.5}
{"ts": "2026-12-01T02:57:55.071+00:00", "service": "checkout", "level": "ERROR", "event": "checkout_failed", "request_id": "req-slow-1", "order_id": "ord_4cf745fc", "status": 504, "reason": "timeout", "latency_ms": 2002.4}
```

#### Following the request ID through both services (`python3 trace.py req-slow-1`)

![trace.py req-slow-1 merges checkout and payment logs: injected delay, checkout timeout at 2s, payment completes at 5s](screenshots/03-trace-failed-request.png)

```
02:57:53.069  checkout INFO  checkout_received     {"order_id": "ord_4cf745fc", "amount": 49.99}
02:57:53.069  checkout INFO  payment_call_started  {"url": "http://127.0.0.1:8002/pay", "timeout_s": 2.0}
02:57:53.069  payment  INFO  payment_received      {"order_id": "ord_4cf745fc", "amount": 49.99}
02:57:53.069  payment  WARN  injected_delay        {"delay_seconds": 5.0}
02:57:55.070  checkout ERROR payment_call_failed   {"reason": "timeout", "error": "payment service did not respond within 2.0s", "latency_ms": 2001.5}
02:57:55.071  checkout ERROR checkout_failed       {"order_id": "ord_4cf745fc", "status": 504, "reason": "timeout", "latency_ms": 2002.4}
02:57:58.075  payment  INFO  payment_completed     {"status": 200, "latency_ms": 5005.2}
```

The trace shows where the time went. Payment received the request immediately, logged the injected 5s delay, and Checkout gave up 2s later. It also shows a real distributed-systems hazard: **Payment finished and approved the charge 3s after Checkout had already told the customer the order failed.** The logs from either service alone would not show this, but joining them on the request ID does. In a production system you would fix this with idempotency keys, or by having Checkout reconcile or cancel late payments.

#### Metrics showing the failure

```
  [checkout /metrics after failure]
    total=8 success=5 failure=3 reasons={'timeout': 3}
    error_rate(all)=0.375  error_rate(last 8)=0.375
    latency avg=751.8ms p95=2002.9ms max=2002.9ms  recent_avg=751.8ms
```

The error rate went from 0 to 37.5%, every failure is labelled `timeout`, and p95 latency jumped from 3.9ms to about 2003ms, which is the timeout value.

### 3. Recovery (delay removed)

![Recovery: ten checkouts return HTTP 200 in about 1ms, recent error rate 0.0, all-time error rate falls to 0.167](screenshots/05-recovery.png)

Final Checkout metrics from `curl -s localhost:8001/metrics | python3 -m json.tool`:

![Checkout /metrics JSON after recovery: 18 total, 15 success, 3 timeout failures, recent window error rate 0.0 and avg latency 1.0ms](screenshots/06-checkout-metrics.png)

```
PHASE 3: RECOVERY - Payment delay removed
   (200, {'delay_seconds': 0.0})
  req-recover-1  -> HTTP 200      2.8 ms  confirmed
  req-recover-2  -> HTTP 200      1.7 ms  confirmed
  ...
  req-recover-10 -> HTTP 200      1.1 ms  confirmed

  [checkout /metrics after recovery]
    total=18 success=15 failure=3 reasons={'timeout': 3}
    error_rate(all)=0.167  error_rate(last 10)=0.0
    latency avg=334.6ms p95=2002.7ms max=2002.9ms  recent_avg=0.9ms
```

| Metric (Checkout) | Baseline | During failure | After recovery |
|---|---|---|---|
| Error rate (all-time) | 0.0 | 0.375 | **0.167** (falling) |
| Error rate (last 10 requests) | 0.0 | 0.375 | **0.0** |
| Avg latency (recent window) | 1.2 ms | 751.8 ms | **0.9 ms** |
| Per-request latency | ~1 ms | ~2004 ms (timeout) | **~1–3 ms** |

- Requests succeed again: 10 of 10 returned 200.
- The error rate is falling. The all-time rate dropped from 0.375 to 0.167 and keeps dropping with every successful request. The recent-window rate is back to 0.
- Latency is back to normal: about 1ms per request, the same as the baseline. The all-time p95 still shows the three 2s timeouts in its history, which is why the recent window is the better signal for current health.

## Reflection

**How do logs, traces, and metrics help diagnose failures in a distributed system?**

Metrics tell you *that* something is wrong and how big the problem is. In this lab, Checkout's error rate jumped to 37.5%, p95 latency rose to exactly the 2s timeout, and every failure was labelled `timeout`. Logs tell you *what* happened inside each service: Checkout logged a timeout and a 504, and Payment logged an injected 5s delay. Traces, here a shared `X-Request-ID`, connect those separate log streams into one timeline. That timeline showed that the slowness came from Payment rather than the network or Checkout, and that Payment still approved the charge after Checkout had given up. Together the three signals take you from an alert to the root cause quickly; any one of them alone would leave you guessing which service is at fault.
