# CHAOS-Flow : pipeline « une commande »

Sur le frontend, dans `tmux` :

    source ~/venvs/enoslib/bin/activate
    pip install -r requirements.txt
    python experiment.py scenarios/trivial.yaml

- Aucun job `chaos-k3s` en cours : le script réserve, installe, mesure, puis libère (`--keep` pour garder).
- Job `chaos-k3s` déjà en cours : il est réutilisé et n'est jamais libéré par le script.

Résultats dans `results/<scénario>-<date>/` : `requests.csv`, `prometheus.json`, `latency.png`, `summary.json`.

Pas encore fait : YOLO11 (service factice), routeur edge/cloud, netem, HPA, contrôleur, qualité et coût.
