"""Payment Service (port 8002).

POST /pay            -> charge an order (honours X-Request-ID)
GET  /metrics        -> JSON metrics
POST /admin/delay    -> {"seconds": N} injects an artificial delay (0 removes it)
GET  /health         -> liveness check

The delay can also be set at startup with PAYMENT_DELAY_SECONDS=N.
"""
import json
import os
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import TRACE_HEADER, Metrics, log, now_ms

SERVICE = "payment"
PORT = int(os.environ.get("PAYMENT_PORT", "8002"))

metrics = Metrics()
state = {"delay_seconds": float(os.environ.get("PAYMENT_DELAY_SECONDS", "0"))}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silence default access log; we emit JSON logs instead
        pass

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if hasattr(self, "request_id"):
            self.send_header(TRACE_HEADER, self.request_id)
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        if self.path == "/metrics":
            self._send(200, {"service": SERVICE, "delay_seconds": state["delay_seconds"], **metrics.snapshot()})
        elif self.path == "/health":
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/admin/delay":
            state["delay_seconds"] = float(self._body().get("seconds", 0))
            log(SERVICE, "WARN", "delay_configured", delay_seconds=state["delay_seconds"])
            self._send(200, {"delay_seconds": state["delay_seconds"]})
            return
        if self.path != "/pay":
            self._send(404, {"error": "not found"})
            return

        self.request_id = self.headers.get(TRACE_HEADER) or str(uuid.uuid4())
        start = now_ms()
        try:
            order = self._body()
            log(SERVICE, "INFO", "payment_received", request_id=self.request_id,
                order_id=order.get("order_id"), amount=order.get("amount"))

            delay = state["delay_seconds"]
            if delay > 0:
                log(SERVICE, "WARN", "injected_delay", request_id=self.request_id, delay_seconds=delay)
                time.sleep(delay)

            result = {"status": "approved", "payment_id": "pay_" + uuid.uuid4().hex[:8],
                      "order_id": order.get("order_id"), "request_id": self.request_id}
            latency = now_ms() - start
            try:
                self._send(200, result)
                metrics.record(True, latency)
                log(SERVICE, "INFO", "payment_completed", request_id=self.request_id,
                    status=200, latency_ms=round(latency, 1))
            except (BrokenPipeError, ConnectionResetError):
                # The caller gave up (timed out) before we answered.
                metrics.record(False, latency, "client_disconnected")
                log(SERVICE, "ERROR", "payment_response_undeliverable", request_id=self.request_id,
                    latency_ms=round(latency, 1), reason="caller closed connection (likely timed out)")
        except Exception as e:  # keep the service alive on any error
            latency = now_ms() - start
            metrics.record(False, latency, type(e).__name__)
            log(SERVICE, "ERROR", "payment_failed", request_id=self.request_id,
                error=str(e), latency_ms=round(latency, 1))
            self._send(500, {"error": "payment failed", "request_id": self.request_id})


if __name__ == "__main__":
    os.makedirs("logs", exist_ok=True)
    log(SERVICE, "INFO", "service_started", port=PORT, delay_seconds=state["delay_seconds"])
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
