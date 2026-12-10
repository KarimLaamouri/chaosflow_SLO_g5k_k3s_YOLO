"""Service d'inférence FACTICE : consomme du CPU par image, sans YOLO.

Contrat à conserver quand YOLO le remplacera :
  POST /infer (octets de l'image) -> JSON ; GET /healthz ; GET /metrics
"""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CPU_S = float(os.environ.get("FAKE_INFERENCE_MS", "30")) / 1000
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5)
lock = threading.Lock()
counts = [0] * len(BUCKETS)
total = 0
total_s = 0.0


def infer():
    end = time.thread_time() + CPU_S
    while time.thread_time() < end:
        pass


def metrics():
    with lock:
        c, n, s = list(counts), total, total_s
    out = ["# TYPE infer_duration_seconds histogram"]
    out += ['infer_duration_seconds_bucket{le="%s"} %d' % x for x in zip(BUCKETS, c)]
    out += ['infer_duration_seconds_bucket{le="+Inf"} %d' % n,
            "infer_duration_seconds_sum %f" % s,
            "infer_duration_seconds_count %d" % n,
            "# TYPE process_cpu_seconds_total counter",
            "process_cpu_seconds_total %f" % time.process_time()]
    return "\n".join(out) + "\n"


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype="application/json"):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            self.reply(200, '{"ok": true}')
        elif self.path == "/metrics":
            self.reply(200, metrics(), "text/plain; version=0.0.4")
        else:
            self.reply(404, "{}")

    def do_POST(self):
        global total, total_s
        size = int(self.headers.get("Content-Length", 0))
        self.rfile.read(size)
        if self.path != "/infer":
            return self.reply(404, "{}")
        start = time.perf_counter()
        infer()
        took = time.perf_counter() - start
        with lock:
            total += 1
            total_s += took
            for i, b in enumerate(BUCKETS):
                counts[i] += took <= b
        self.reply(200, json.dumps({"model": "fake", "detections": [],
                                    "inference_ms": round(took * 1000, 2)}))

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
