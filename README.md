# CHAOS-Flow
 
Gestion de ressources sensible au SLO pour l'analyse vidéo temps réel sur le continuum edge–cloud.
 
Projet 3A, TAF LOGIN, IMT Atlantique, 2026–2027. Encadrants : Daniel Balouek et Clément Nunes.
 
> **État au 10 décembre 2026.** Le pipeline d'expérimentation fonctionne de bout en bout sur Grid'5000.
> Le service d'inférence est encore **factice** : il occupe le CPU 30 ms par image, sans YOLO.
> Les latences actuelles valident la chaîne de mesure, pas les performances du futur système.
 
## Sommaire
 
1. [Le projet](#1-le-projet)
2. [Ce que fait ce dépôt](#2-ce-que-fait-ce-dépôt)
3. [Installation](#3-installation)
4. [Lancer une expérience](#4-lancer-une-expérience)
5. [Lire les résultats](#5-lire-les-résultats)
6. [Créer un scénario](#6-créer-un-scénario)
7. [Premiers résultats](#7-premiers-résultats)
8. [Organisation du code](#8-organisation-du-code)
9. [Dépannage](#9-dépannage)
10. [Reste à faire](#10-reste-à-faire)
 
## 1. Le projet
 
Des caméras envoient des images à un service de détection d'objets. Ce service peut tourner :
 
- sur l'**edge** : proche des caméras, mais avec peu de CPU ;
- dans le **cloud** : plus puissant, mais plus loin sur le réseau.
 
Quand la charge ou le réseau change, il faut réagir : ajouter des répliques, envoyer du trafic vers le cloud,
ou réduire la qualité. Nous voulons construire un **contrôleur** qui fait ces choix automatiquement, en
respectant les objectifs de service (SLO) au moindre coût d'infrastructure.
 
### Les quatre SLO
 
Ils doivent être respectés en même temps, sur chaque fenêtre de 60 s.
 
| SLO | Seuil | Mesuré aujourd'hui |
|---|---|---|
| Latence bout-en-bout p95 | < 250 ms | Oui |
| Taux de succès | > 99 % | Oui |
| Fraîcheur (âge de l'image au retour du résultat) | < 500 ms | Non, règle de calcul à valider |
| Qualité de détection | ≥ 0,7 | Non, demande YOLO et une vidéo annotée |
 
### Les six leviers du contrôleur
 
Répliques edge, répliques cloud, répartition du trafic, modèle YOLO11, résolution, fréquence d'images.
 
### La démarche
 
1. **Automatiser l'expérience** avec un service factice, pour valider l'infrastructure. *Fait.*
2. **Intégrer YOLO11 et le profiler** : latence selon le modèle, la résolution et les CPU.
3. **Construire le MVP** : scénario A, configuration statique, HPA et contrôleur simple.
4. **Étendre** aux scénarios B à E et à l'heuristique gloutonne.
5. **Mener la campagne** : mêmes charges pour chaque politique, au moins 3 répétitions.
 
## 2. Ce que fait ce dépôt
 
Une seule commande, lancée depuis un frontend Grid'5000, exécute toute l'expérience :
 
```bash
python experiment.py scenarios/trivial.yaml
```
 
| Étape | Outil |
|---|---|
| 1. Réserver 3 nœuds et installer Debian 13 | EnOSlib (OAR et Kadeploy) |
| 2. Installer k3s et étiqueter les nœuds | EnOSlib, `kubectl` |
| 3. Déployer le service et Prometheus | Ansible (`playbook.yml`) |
| 4. Envoyer la charge | `app/client.py` |
| 5. Récupérer les mesures, vérifier les SLO, tracer la figure | `experiment.py` |
| 6. Libérer les nœuds | EnOSlib |
 
### Architecture actuelle
 
```mermaid
flowchart LR
    F["Frontend<br/>experiment.py"] -->|SSH, Ansible| M
    subgraph M["Nœud master (role=control)"]
        C["client.py<br/>simule les caméras"]
        P["Prometheus"]
    end
    subgraph E["Nœud edge (role=edge)"]
        S["Service infer<br/>port 30080"] --> R["Pods infer-edge<br/>1 à N répliques"]
    end
    subgraph K["Nœud cloud (role=cloud)"]
        V["Vide pour l'instant"]
    end
    C -->|images| S
    P -.->|mesures toutes les 5 s| R
```
 
À retenir :
 
- **Le client n'est pas un pod.** C'est un programme Python lancé sur le master. Il simule toutes les caméras.
- **Une réplique est un pod.** Toutes les répliques edge tournent sur le même nœud edge.
- **La charge est en boucle ouverte.** Les images partent à heure fixe, même si les réponses tardent, comme
  avec de vraies caméras. La latence est comptée depuis l'heure d'envoi prévue.
 
## 3. Installation
 
Il faut un compte Grid'5000. Tout se fait **sur le frontend**, pas sur un nœud réservé.
 
```bash
ssh nantes.g5k          # adapter à votre configuration SSH
```
 
**Récupérer le code :**
 
```bash
git clone https://github.com/KarimLaamouri/chaosflow_SLO_g5k_k3s_YOLO.git chaosflow
cd chaosflow
```
 
**Créer l'environnement Python**, une seule fois :
 
```bash
python3 -m venv ~/venvs/enoslib
source ~/venvs/enoslib/bin/activate
pip install -U pip
pip install -r requirements.txt
```
 
Depuis le frontend, l'API Grid'5000 a fonctionné sans mot de passe. Le message
`No such file or directory: '.python-grid5000.yaml'` est donc sans gravité.
 
## 4. Lancer une expérience
 
```bash
tmux                                        # protège l'essai si la connexion coupe
source ~/venvs/enoslib/bin/activate
cd ~/chaosflow
python experiment.py scenarios/trivial.yaml
```
 
Comptez environ 5 min d'installation, plus la durée de charge, si des nœuds sont libres. L'essai est terminé
quand ces lignes s'affichent :
 
```
PIPELINE OK : 1500 images, succès 100.0 %, p95 33 ms, 0/5 fenêtre(s) hors SLO
libération des nœuds
```
 
`PIPELINE OK` signifie que **la mesure est allée au bout**, pas que le SLO est respecté. Pour le SLO, regardez
le nombre de fenêtres hors SLO.
 
### Quand les nœuds sont-ils libérés ?
 
| Situation | Comportement |
|---|---|
| Aucun job `chaos-k3s` en cours | Le script réserve, puis libère à la fin, même après une erreur ou un Ctrl-C |
| Même cas, avec `--keep` | Les nœuds sont gardés : **à vous de les libérer** |
| Un de vos jobs `chaos-k3s` tourne déjà | Il est réutilisé et jamais libéré par le script |
 
> **Note :** sans `--keep`, un job créé par le script est libéré dès la fin de l'essai. Avec `--keep`, il expire
> automatiquement 2 h après son démarrage (`walltime`), ou avant si vous faites `oardel <numéro>`.
 
Pour enchaîner plusieurs essais sans tout réinstaller :
 
```bash
python experiment.py scenarios/charge-1rep.yaml --keep
python experiment.py scenarios/charge-3rep.yaml
oarstat -u              # donne le numéro du job
oardel <numéro>         # libère les nœuds
```
 
Vérifiez toujours avec `oarstat -u` qu'il ne reste rien. Les réservations doivent respecter la charte
Grid'5000 : `usagepolicycheck -t` permet de le contrôler.
 
### Regarder le cluster pendant un essai
 
`kubectl` est installé sur le master, pas sur le frontend. Le nom du master s'affiche au début de l'essai.
 
```bash
ssh root@econome-X kubectl get nodes -L role
ssh root@econome-X kubectl -n chaosflow get pods -o wide
```
 
## 5. Lire les résultats
 
Chaque essai crée un dossier `results/<scénario>-<date>/`.
 
| Fichier | Contenu |
|---|---|
| `summary.json` | Succès, p95, état du SLO par fenêtre, nœuds utilisés, durée totale |
| `requests.csv` | Une ligne par image : caméra, heure, latence, statut |
| `latency.png` | Latence de chaque image, p95 par fenêtre et seuil du SLO |
| `prometheus.json` | Mesures côté serveur : images traitées, CPU, durée de calcul |
| `scenario.yaml` | Copie du scénario utilisé |
| `inventory.yml`, `vars.json` | Générés par `experiment.py` à partir des nœuds réservés par EnOSlib et du scénario, pour lancer `playbook.yml` (service et Prometheus) automatiquement |
 
Deux pièges :
 
- **Le p95 ne compte que les images réussies.** Lisez-le toujours avec le taux de succès.
- **Le p95 de `prometheus.json` est approximatif**, car ses tranches de mesure sont larges. Pour le SLO, la
  référence est `requests.csv`.
 
`results/` n'est pas versionné. Pour conserver un essai utile au rapport, copiez son dossier dans
`reference-runs/`. Les homes Grid'5000 ne sont pas sauvegardés : gardez aussi une copie ailleurs.
 
## 6. Créer un scénario
 
Copiez un fichier existant, changez son `name`, puis modifiez les valeurs. Toutes les clés sont obligatoires,
et une clé inconnue est refusée.
 
```bash
cp scenarios/trivial.yaml scenarios/mon-essai.yaml
```
 
| Clé | Rôle | Exemple |
|---|---|---|
| `name` | Nom du dossier de résultats | `trivial` |
| `job_name` | Nom du job OAR ; un job du même nom est réutilisé | `chaos-k3s` |
| `site`, `cluster` | Où réserver les 3 nœuds | `nantes`, `econome` |
| `walltime` | Durée de réservation, entre guillemets | `"2:00:00"` |
| `environment` | Image système, voir `kaenv3 -l` | `debian13-nfs` |
| `k3s_version` | Version de k3s | `v1.37.2+k3s1` |
| `edge_replicas` | Nombre de pods sur l'edge | `3` |
| `edge_cpu` | CPU maximum par pod | `"1"` |
| `fake_inference_ms` | Temps CPU simulé par image | `30` |
| `cameras`, `fps` | Nombre de caméras et images/s par caméra | `4`, `15` |
| `frame_kb` | Taille d'une image, en Ko | `50` |
| `duration_s` | Durée de la charge, en secondes | `120` |
 
Pour estimer si une configuration suffit :
 
```
CPU nécessaires = caméras × fps × temps CPU par image (en secondes)
Exemple : 4 × 15 × 0,030 = 1,8 CPU. Une réplique d'un CPU sature, trois suffisent.
```
 
Gardez une marge : près de 100 % d'utilisation, les files d'attente font vite monter la latence.
 
## 7. Premiers résultats
 
Essais du 10 décembre 2026 sur `econome`, avec le service factice de 30 ms. **Un seul essai par configuration.**
 
| Scénario | Charge | Répliques | Succès | p95 | Fenêtres hors SLO |
|---|---|---|---|---|---|
| `trivial` | 5 images/s, 5 min | 1 | 100 % | 33 ms | 0/5 |
| `charge-1rep` | 60 images/s, 2 min | 1 | 51,1 % | 1 461 ms | 2/2 |
| `charge-3rep` | 60 images/s, 2 min | 3 | 100 % | 101 ms | 0/2 |
 
- Une réplique traite au mieux 33 images/s (1 s / 30 ms). À 60 images/s, elle sature.
- Avec trois répliques, les SLO de latence et de succès sont respectés.
- `charge-3rep` est parti de zéro : environ 6 min 30 au total, dont 2 min de charge.
 
| 1 réplique | 3 répliques |
|---|---|
| ![Latence avec 1 réplique](reference-runs/charge-1rep-20261210-104503/latency.png) | ![Latence avec 3 répliques](reference-runs/charge-3rep-20261210-105205/latency.png) |
 
Ces essais reprennent la charge de pointe du scénario A. Ils ne remplacent pas ce scénario, qui demande une
montée progressive, YOLO et une comparaison entre politiques.
 
## 8. Organisation du code
 
```
├── experiment.py          # enchaîne toutes les étapes
├── playbook.yml           # déploie le service et Prometheus
├── requirements.txt       # dépendances Python du frontend
├── app/
│   ├── service.py         # service d'inférence (factice), exécuté dans les pods
│   └── client.py          # générateur de charge, exécuté sur le master
├── templates/app.yaml.j2  # manifests Kubernetes
├── scenarios/             # un fichier YAML par expérience
├── reference-runs/        # essais conservés
└── results/               # essais locaux, non versionnés
```
 
| Je veux modifier… | Fichier |
|---|---|
| La réservation, k3s ou les labels | `experiment.py` : `make_provider`, `ensure_k3s` |
| Le traitement d'une image | `app/service.py` |
| La façon d'envoyer les images | `app/client.py` |
| Les pods, les CPU, Prometheus | `templates/app.yaml.j2` |
| Les calculs de SLO et les figures | `experiment.py` : `analyse` |
 
Le service qui remplacera la version factice doit garder la même interface sur le port 8000 :
 
- `POST /infer` : reçoit une image, renvoie les détections en JSON ;
- `GET /healthz` : indique que le pod est prêt ;
- `GET /metrics` : mesures pour Prometheus. `experiment.py` lit `infer_duration_seconds` et
  `process_cpu_seconds_total`.
 
## 9. Dépannage
 
| Symptôme | Que faire |
|---|---|
| `ModuleNotFoundError: enoslib` | Activer le venv : `source ~/venvs/enoslib/bin/activate` |
| `kubectl: command not found` | Vous êtes sur le frontend : passer par `ssh root@<master> kubectl …` |
| Longue attente avant le démarrage du job | Pas de nœud libre : essayer un autre `cluster` du site |
| `Waiting for the end of deployment` se répète | Normal pendant l'installation de Debian, souvent quelques minutes |
| Blocage sur « Attendre les déploiements » | `ssh root@<master> kubectl -n chaosflow describe pods` |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` en se connectant à un nœud réservé | Normal si le nœud a été réinstallé depuis votre dernière connexion : `ssh-keygen -R <nom affiché>`, puis se reconnecter |
| Le job se termine pendant l'essai | Walltime dépassé : relancer le script |
| `scénario invalide` | Le message liste les clés manquantes ou inconnues |
 
Avec l'image `debian13-nfs`, `/home/<login>` sur un nœud est votre **vrai home**. Un fichier supprimé là-bas
l'est aussi sur le frontend.
 
## 10. Reste à faire
 
**Phase actuelle : application et profilage**
 
- [x] Cluster k3s edge/cloud sur Grid'5000
- [x] Pipeline « une commande » validé depuis zéro
- [x] Mesure de la latence et du succès, Prometheus
- [ ] Service YOLO11 (n/320, n/640, s/640 pour commencer)
- [ ] Profilage sur CPU et scores de qualité
- [ ] Client qui rejoue une vidéo annotée
- [ ] Routeur edge/cloud
- [ ] Fraîcheur, qualité, p99, débit, Grafana
 
**MVP**
 
- [ ] Montée progressive de la charge (scénario A)
- [ ] HPA
- [ ] Contrôleur simple à seuils
 
**Ensuite**
 
- [ ] Réseau dégradé avec `tc/netem`, plafond de 4 CPU sur l'edge, modèle de coût
- [ ] Heuristique gloutonne
- [ ] Scénarios B à E, répétitions et intervalles de confiance
 
**Limites connues**
 
- Edge et cloud utilisent le même matériel (`econome`), alors que le cahier des charges en prévoit deux types.
- Le client partage le master avec Prometheus et k3s. Un nœud dédié serait préférable pour la campagne.
 
