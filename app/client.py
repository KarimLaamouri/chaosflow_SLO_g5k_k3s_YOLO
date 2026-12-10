"""Générateur de charge en BOUCLE OUVERTE (bibliothèque standard seulement).

Les images partent à heure fixe, même si les réponses tardent. La latence est
comptée depuis l'heure d'émission PRÉVUE, donc l'attente côté client est incluse.
"""
import argparse
import csv
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

p = argparse.ArgumentParser()
p.add_argument("--url", required=True)
p.add_argument("--cameras", type=int, required=True)
p.add_argument("--fps", type=float, required=True)
p.add_argument("--duration", type=float, required=True)
p.add_argument("--frame-kb", type=int, required=True)
p.add_argument("--out", required=True)
a = p.parse_args()

frame = os.urandom(a.frame_kb * 1024)
TIMEOUT_S = 2
t0 = time.monotonic() + 1
wall0 = time.time() + 1


def send(cam, seq, due):
    status = "ok"
    try:
        req = urllib.request.Request(a.url, data=frame, method="POST",
                                     headers={"Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            r.read()
    except Exception as e:
        status = type(e).__name__
    latency = (time.monotonic() - t0 - due) * 1000
    return cam, seq, "%.3f" % due, "%.3f" % (wall0 + due), "%.2f" % latency, status


# Les caméras sont décalées pour ne pas émettre toutes au même instant.
plan = sorted(((seq + cam / a.cameras) / a.fps, cam, seq)
              for cam in range(a.cameras) for seq in range(int(a.duration * a.fps)))
workers = int(a.cameras * a.fps * TIMEOUT_S * 2) + 4
with ThreadPoolExecutor(workers) as pool:
    futures = []
    for due, cam, seq in plan:
        time.sleep(max(0, t0 + due - time.monotonic()))
        futures.append(pool.submit(send, cam, seq, due))
    rows = [f.result() for f in futures]

with open(a.out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["camera", "seq", "t_s", "timestamp", "latency_ms", "status"])
    w.writerows(rows)
print("%d images envoyées" % len(rows))
