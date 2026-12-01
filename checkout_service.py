"""Checkout Service (port 8001).

POST /checkout -> creates an order and calls Payment Service POST /pay
GET  /metrics  -> JSON metrics (checkout requests + outbound payment calls)
GET  /health   -> liveness check

Generates (or reuses) an X-Request-ID and forwards it to Payment so a single
request can be followed through both services' logs.
"""
import json
import os
import socket
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import TRACE_HEADER, Metrics, log, now_ms

SERVICE = "checkout"
PORT = int(os.environ.get("CHECKOUT_PORT", "8001"))
PAYMENT_URL = os.environ.get("PAYMENT_URL", "http://127.0.0.1:8002/pay")
PAYMENT_TIMEOUT_SECONDS = float(os.environ.get("PAYMENT_TIMEOUT_SECONDS", "2.0"))

checkout_metrics = Metrics()
payment_call_metrics = Metrics()


def call_payment(request_id, order):
    """Call Payment Service. Returns (ok, http_status, body_or_error, latency_ms)."""
    req = urllib.request.Request(
        PAYMENT_URL,
        data=json.dumps(order).encode(),
        headers={"Content-Type": "application/json", TRACE_HEADER: request_id},
        method="POST",
    )
    start = now_ms()
    log(SERVICE, "INFO", "payment_call_started", request_id=request_id,
        url=PAYMENT_URL, timeout_s=PAYMENT_TIMEOUT_SECONDS)
    try:
        with urllib.request.urlopen(req, timeout=PAYMENT_TIMEOUT_SECONDS) as resp:
            body = json.loads(resp.read())
            latency = now_ms() - start
            payment_call_metrics.record(True, latency)
            log(SERVICE, "INFO", "payment_call_succeeded", request_id=request_id,
                status=resp.status, latency_ms=round(latency, 1))
            return True, resp.status, body, latency
    except (socket.timeout, TimeoutError) as e:
        reason = "timeout"
        err = f"payment service did not respond within {PAYMENT_TIMEOUT_SECONDS}s"
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            reason = "timeout"
            err = f"payment service did not respond within {PAYMENT_TIMEOUT_SECONDS}s"
        else:
            reason = "unreachable"
            err = str(e.reason)
    except Exception as e:
        reason = type(e).__name__
        err = str(e)
    latency = now_ms() - start
    payment_call_metrics.record(False, latency, reason)
    log(SERVICE, "ERROR", "payment_call_failed", request_id=request_id,
        reason=reason, error=err, latency_ms=round(latency, 1))
    return False, None, {"reason": reason, "error": err}, latency


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, request_id=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if request_id:
            self.send_header(TRACE_HEADER, request_id)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/metrics":
            self._send(200, {
                "service": SERVICE,
                "payment_timeout_s": PAYMENT_TIMEOUT_SECONDS,
                "checkout": checkout_metrics.snapshot(),
                "outbound_payment_calls": payment_call_metrics.snapshot(),
            })
        elif self.path == "/health":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/checkout":
            self._send(404, {"error": "not found"})
            return

        request_id = self.headers.get(TRACE_HEADER) or str(uuid.uuid4())
        start = now_ms()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            order = {
                "order_id": "ord_" + uuid.uuid4().hex[:8],
                "item": payload.get("item", "widget"),
                "amount": payload.get("amount", 19.99),
            }
            log(SERVICE, "INFO", "checkout_received", request_id=request_id,
                order_id=order["order_id"], amount=order["amount"])

            ok, _, result, _ = call_payment(request_id, order)
            latency = now_ms() - start

            if ok:
                checkout_metrics.record(True, latency)
                log(SERVICE, "INFO", "checkout_completed", request_id=request_id,
                    order_id=order["order_id"], status=200, latency_ms=round(latency, 1))
                self._send(200, {"status": "confirmed", "order_id": order["order_id"],
                                 "payment": result, "request_id": request_id}, request_id)
            else:
                status = 504 if result["reason"] == "timeout" else 502
                checkout_metrics.record(False, latency, result["reason"])
                log(SERVICE, "ERROR", "checkout_failed", request_id=request_id,
                    order_id=order["order_id"], status=status, reason=result["reason"],
                    latency_ms=round(latency, 1))
                self._send(status, {"status": "failed", "order_id": order["order_id"],
                                    "error": result["error"], "request_id": request_id}, request_id)
        except Exception as e:  # never let one bad request kill the service
            latency = now_ms() - start
            checkout_metrics.record(False, latency, type(e).__name__)
            log(SERVICE, "ERROR", "checkout_error", request_id=request_id, error=str(e),
                latency_ms=round(latency, 1))
            self._send(500, {"status": "error", "request_id": request_id}, request_id)


if __name__ == "__main__":
    os.makedirs("logs", exist_ok=True)
    log(SERVICE, "INFO", "service_started", port=PORT, payment_url=PAYMENT_URL,
        payment_timeout_s=PAYMENT_TIMEOUT_SECONDS)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
