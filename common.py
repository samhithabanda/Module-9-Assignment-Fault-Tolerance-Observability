"""Shared observability helpers: structured logging and in-memory metrics.

Standard library only, so the lab runs with nothing but Python 3.8+.
"""
import json
import threading
import time
from collections import deque
from datetime import datetime, timezone

TRACE_HEADER = "X-Request-ID"


def log(service, level, event, **fields):
    """Print one JSON log line to stdout and append it to logs/<service>.log."""
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "service": service,
        "level": level,
        "event": event,
        **fields,
    }
    line = json.dumps(record)
    print(line, flush=True)
    try:
        with open(f"logs/{service}.log", "a") as f:
            f.write(line + "\n")
    except FileNotFoundError:
        pass


class Metrics:
    """Request count, success/failure count and latency, overall and over a recent window."""

    def __init__(self, window=10):
        self._lock = threading.Lock()
        self.total = 0
        self.success = 0
        self.failure = 0
        self.failure_reasons = {}
        self.latencies_ms = []
        self.recent = deque(maxlen=window)  # (ok, latency_ms)

    def record(self, ok, latency_ms, reason=None):
        with self._lock:
            self.total += 1
            if ok:
                self.success += 1
            else:
                self.failure += 1
                if reason:
                    self.failure_reasons[reason] = self.failure_reasons.get(reason, 0) + 1
            self.latencies_ms.append(latency_ms)
            self.recent.append((ok, latency_ms))

    @staticmethod
    def _pct(values, p):
        if not values:
            return 0.0
        s = sorted(values)
        k = min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))
        return round(s[k], 1)

    def snapshot(self):
        with self._lock:
            recent_lat = [l for _, l in self.recent]
            recent_fail = sum(1 for ok, _ in self.recent if not ok)
            return {
                "requests_total": self.total,
                "requests_success": self.success,
                "requests_failure": self.failure,
                "failure_reasons": dict(self.failure_reasons),
                "error_rate": round(self.failure / self.total, 3) if self.total else 0.0,
                "latency_ms": {
                    "avg": round(sum(self.latencies_ms) / len(self.latencies_ms), 1) if self.latencies_ms else 0.0,
                    "p50": self._pct(self.latencies_ms, 50),
                    "p95": self._pct(self.latencies_ms, 95),
                    "max": round(max(self.latencies_ms), 1) if self.latencies_ms else 0.0,
                },
                "recent_window": {
                    "size": len(self.recent),
                    "error_rate": round(recent_fail / len(self.recent), 3) if self.recent else 0.0,
                    "avg_latency_ms": round(sum(recent_lat) / len(recent_lat), 1) if recent_lat else 0.0,
                },
            }


def now_ms():
    return time.perf_counter() * 1000

