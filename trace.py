"""Follow one request across both services by its request/trace ID.

Usage: python3 trace.py <request_id>
Reads logs/checkout.log and logs/payment.log, merges them by timestamp.
"""
import json
import sys


def trace(request_id):
    events = []
    for name in ("checkout", "payment"):
        try:
            with open(f"logs/{name}.log") as f:
                for line in f:
                    rec = json.loads(line)
                    if rec.get("request_id") == request_id:
                        events.append(rec)
        except FileNotFoundError:
            pass
    events.sort(key=lambda r: r["ts"])
    for r in events:
        extra = {k: v for k, v in r.items() if k not in ("ts", "service", "level", "event", "request_id")}
        print(f'{r["ts"]}  {r["service"]:<8} {r["level"]:<5} {r["event"]:<30} {json.dumps(extra)}')
    return events


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 trace.py <request_id>")
    if not trace(sys.argv[1]):
        sys.exit(f"no log lines found for {sys.argv[1]}")
