#!/usr/bin/env python3
"""CHAOS-Flow : une expérience complète en une commande, depuis un frontend Grid'5000.

    python experiment.py scenarios/trivial.yaml

EnOSlib (réservation, Debian, k3s, labels) -> playbook (app, Prometheus) -> charge
-> mesures -> figure -> libération.

Si un job du même nom tourne déjà, il est réutilisé et n'est PAS libéré à la fin.
"""
import argparse
import csv
import json
import math
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import enoslib as en
import yaml

ROOT = Path(__file__).resolve().parent
SSH_OPTS = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "ServerAliveInterval=15"]
KEYS = {"name", "job_name", "site", "cluster", "walltime", "environment", "k3s_version",
        "edge_replicas", "edge_cpu", "fake_inference_ms",
        "cameras", "fps", "frame_kb", "duration_s"}
# Cache Docker Hub de Grid'5000 ; k3s se rabat sur Docker Hub s'il ne répond pas.
REGISTRIES = 'mirrors:\n  docker.io:\n    endpoint: ["http://docker-cache.grid5000.fr"]\n'
SLO_P95_MS, SLO_SUCCESS, WINDOW_S = 250, 0.99, 60


class Failure(Exception):
    pass


def log(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def run(cmd, capture=False, **kw):
    log("$ " + " ".join(shlex.quote(str(c)) for c in cmd))
    r = subprocess.run([str(c) for c in cmd], universal_newlines=True,
                       stdout=subprocess.PIPE if capture else None, **kw)
    if r.returncode:
        raise Failure("échec (code %d) : %s" % (r.returncode, cmd[0]))
    return r.stdout


def ssh(node, command, capture=False):
    return run(["ssh"] + SSH_OPTS + ["root@" + node, command], capture)


def load_scenario(path):
    s = yaml.safe_load(Path(path).read_text())
    if set(s) != KEYS:
        raise Failure("scénario invalide. Clés manquantes : %s ; inconnues : %s"
                      % (sorted(KEYS - set(s)), sorted(set(s) - KEYS)))
    if not isinstance(s["walltime"], str):
        raise Failure('walltime doit être entre guillemets, ex. "1:00:00"')
    return s


def preflight():
    missing = [t for t in ("ssh", "scp", "ansible-playbook") if not shutil.which(t)]
    if missing:
        raise Failure("commandes introuvables : %s (venv activé ?)" % ", ".join(missing))
    import matplotlib  # noqa: F401  échouer avant de réserver, pas après


def make_provider(s):
    # Garder l'ordre master, edge, cloud : EnOSlib en déduit le rôle de chaque nœud.
    net = en.G5kNetworkConf(type="prod", roles=["net"], site=s["site"])
    conf = en.G5kConf.from_settings(job_name=s["job_name"], walltime=s["walltime"],
                                    job_type=["deploy"], env_name=s["environment"])
    conf = conf.add_network_conf(net)
    for role in ("master", "edge", "cloud"):
        conf = conf.add_machine(roles=[role], cluster=s["cluster"], nodes=1, primary_network=net)
    return en.G5k(conf.finalize())


def ensure_k3s(s, roles, nodes):
    """Installe k3s, sauf si les 3 nœuds forment déjà un cluster."""
    r = subprocess.run(["ssh"] + SSH_OPTS + ["root@" + nodes[0], "kubectl get nodes -o name"],
                       universal_newlines=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if set(r.stdout.split()) == {"node/" + n for n in nodes}:
        log("cluster k3s déjà en place, installation sautée")
    else:
        with en.actions(roles=roles) as a:
            a.file(path="/etc/rancher/k3s", state="directory")
            a.copy(dest="/etc/rancher/k3s/registries.yaml", content=REGISTRIES)
        en.K3s(master=roles["master"], agent=roles["edge"] + roles["cloud"],
               version=s["k3s_version"], dashboard=False).deploy()
    for node, role in zip(nodes, ("control", "edge", "cloud")):
        ssh(nodes[0], "for i in $(seq 30); do kubectl label node %s role=%s --overwrite && exit 0; "
            "sleep 2; done; exit 1" % (node, role))
    ssh(nodes[0], "kubectl wait --for=condition=Ready node --all --timeout=180s")
    ssh(nodes[0], "kubectl get nodes -L role")


def write_inventory(master, out):
    inv = {"control": {"hosts": {master: {
        "ansible_user": "root", "ansible_python_interpreter": "/usr/bin/python3",
        "ansible_ssh_common_args": " ".join(SSH_OPTS)}}}}
    (out / "inventory.yml").write_text(yaml.safe_dump(inv))


def prometheus(control, query, start, end):
    url = ("http://localhost:30090/api/v1/query_range?start=%d&end=%d&step=5" % (start, end))
    cmd = "curl -sfG %s --data-urlencode %s" % (shlex.quote(url), shlex.quote("query=" + query))
    return json.loads(ssh(control, cmd, True))["data"]["result"]


def p95(values):
    v = sorted(values)
    return v[math.ceil(0.95 * len(v)) - 1] if v else None


def analyse(s, out):
    with open(str(out / "requests.csv")) as f:
        rows = list(csv.DictReader(f))
    expected = s["cameras"] * int(s["duration_s"] * s["fps"])
    if len(rows) != expected:
        raise Failure("%d mesures au lieu de %d" % (len(rows), expected))
    windows = {}
    for r in rows:
        windows.setdefault(int(float(r["t_s"]) // WINDOW_S), []).append(r)
    series = []
    for w, rs in sorted(windows.items()):
        ok = [float(r["latency_ms"]) for r in rs if r["status"] == "ok"]
        q, rate = p95(ok), len(ok) / len(rs)
        series.append({"start_s": w * WINDOW_S, "p95_ms": q, "success": rate,
                       "slo_ok": q is not None and q < SLO_P95_MS and rate > SLO_SUCCESS})
    ok = [r for r in rows if r["status"] == "ok"]
    if not ok:
        raise Failure("aucune image traitée avec succès (voir requests.csv)")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot([float(r["t_s"]) for r in ok], [float(r["latency_ms"]) for r in ok],
            ".", ms=3, alpha=.5, label="images")
    drawn = [w for w in series if w["p95_ms"] is not None]
    ax.hlines([w["p95_ms"] for w in drawn], [w["start_s"] for w in drawn],
              [min(w["start_s"] + WINDOW_S, s["duration_s"]) for w in drawn],
              color="C1", lw=2, label="p95 par fenêtre de 60 s")
    ax.axhline(SLO_P95_MS, color="C3", ls="--", label="SLO p95 = 250 ms")
    ax.set(xlabel="Temps (s)", ylabel="Latence bout-en-bout (ms)", ylim=0,
           title="Scénario %s (service factice)" % s["name"])
    ax.legend()
    fig.tight_layout()
    fig.savefig(str(out / "latency.png"), dpi=150)
    return {"images": len(rows), "success": len(ok) / len(rows),
            "p95_ms": p95([float(r["latency_ms"]) for r in ok]), "windows": series,
            "slo_measured": ["latence", "succès"]}


def experiment(s, nodes, args, out):
    write_inventory(nodes[0], out)
    app_vars = {k: s[k] for k in ("edge_replicas", "edge_cpu", "fake_inference_ms")}
    (out / "vars.json").write_text(json.dumps(app_vars))
    run(["ansible-playbook", "-i", out / "inventory.yml", "-e", "@%s" % (out / "vars.json"),
         args.playbook], cwd=str(ROOT))

    control, edge = nodes[0], nodes[1]
    log("charge : %s caméra(s) x %s images/s pendant %s s" % (s["cameras"], s["fps"], s["duration_s"]))
    start = int(ssh(control, "date +%s", True))
    ssh(control, "python3 /root/client.py --url http://%s:30080/infer --cameras %s --fps %s "
        "--duration %s --frame-kb %s --out /root/requests.csv"
        % (edge, s["cameras"], s["fps"], s["duration_s"], s["frame_kb"]))
    end = int(ssh(control, "date +%s", True))

    run(["scp"] + SSH_OPTS + ["root@%s:/root/requests.csv" % control, out / "requests.csv"])
    metrics = {q: prometheus(control, q, start, end) for q in (
        "infer_duration_seconds_count",
        "rate(process_cpu_seconds_total[30s])",
        "histogram_quantile(0.95, rate(infer_duration_seconds_bucket[30s]))")}
    (out / "prometheus.json").write_text(json.dumps(metrics))
    if not metrics["infer_duration_seconds_count"]:
        raise Failure("Prometheus n'a collecté aucune mesure")
    return analyse(s, out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("scenario")
    ap.add_argument("--playbook", type=lambda p: Path(p).resolve(), default=ROOT / "playbook.yml")
    ap.add_argument("--keep", action="store_true", help="ne pas libérer les nœuds à la fin")
    args = ap.parse_args()
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)

    provider, ours, code, t0 = None, False, 1, time.time()
    try:
        s = load_scenario(args.scenario)
        preflight()
        out = ROOT / "results" / ("%s-%s" % (s["name"], time.strftime("%Y%m%d-%H%M%S")))
        out.mkdir(parents=True)
        shutil.copy(args.scenario, str(out / "scenario.yaml"))
        en.init_logging()
        p = make_provider(s)
        ours = not p.jobs       # job déjà présent : on le réutilise sans jamais le supprimer
        provider = p
        log("nouvelle réservation" if ours else "réutilisation du job « %s »" % s["job_name"])
        roles, _ = provider.init()
        en.wait_for(roles)
        nodes = [roles[r][0].address for r in ("master", "edge", "cloud")]
        log("master, edge, cloud : " + ", ".join(nodes))
        ensure_k3s(s, roles, nodes)
        summary = experiment(s, nodes, args, out)
        summary.update(nodes=nodes, total_min=round((time.time() - t0) / 60, 1))
        (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
        bad = sum(not w["slo_ok"] for w in summary["windows"])
        log("PIPELINE OK : %d images, succès %.1f %%, p95 %.0f ms, %d/%d fenêtre(s) hors SLO"
            % (summary["images"], 100 * summary["success"], summary["p95_ms"],
               bad, len(summary["windows"])))
        log("résultats : %s" % out)
        code = 0
    except KeyboardInterrupt:
        log("INTERROMPU")
    except Exception as e:
        log("ÉCHEC : %s : %s" % (type(e).__name__, e))
    finally:
        if provider and ours and not args.keep:
            log("libération des nœuds")
            try:
                provider.destroy()
            except Exception as e:
                log("ATTENTION : libération échouée (%s). Faire « oarstat -u » puis « oardel <job> »" % e)
                code = 1
        elif provider:
            log("nœuds conservés. Pour les libérer : « oarstat -u » puis « oardel <job> »")
    return code


if __name__ == "__main__":
    sys.exit(main())
