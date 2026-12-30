# AIS Anomaly Detection

**Spotting ships that behave unusually, in real time and across two years of history.**

Ships broadcast their position over AIS. This platform turns those signals into a live map and a ranked list of vessels worth an analyst's attention, each with the reasons behind its score. A high score means *unusual*, never *illegal*: the platform sorts, a human decides.

| 13.4 billion | 699 days | 51.6 million | 367 |
|---|---|---|---|
| AIS rows read, 43% of them duplicates | of Danish AIS history processed | vessel-hours prepared for the models | unit tests, run in CI |

![Anomaly detection view: vessels in alert per day](docs/images/gold-ml.png)

## What it does

- **Live path:** AIS messages go through Kafka to PostGIS, then to a web map over WebSocket. Replaying a message does not create a duplicate.
- **Historical path:** a day-by-day pipeline cleans the raw archives, adds weather and sanctions data, and scores every vessel-hour. It resumes at the right day after a stop.
- **Two complementary models:** an Isolation Forest judges each hour alone, and an attention network reads the previous 24 hours.
- **Explained alerts:** top contributing variables per model, and a flag when rough weather explains the manoeuvre.

<details>
<summary><b>More screenshots</b> (real data, vessel identifiers masked)</summary>

**Why a vessel was flagged**

<img src="docs/images/vessel-explanation.png" width="560" alt="Vessel sheet with the variables behind each model's score">

**Live map**, replaying 98 real vessels received on 22 December 2026

![Live map of the Horn of Africa area](docs/images/live-map.png)

</details>

## Stack

| Area | Tools |
|---|---|
| Streaming | Kafka, Python 3.11, Pydantic, Redis |
| Storage | PostgreSQL/PostGIS, MinIO, Parquet |
| Transformation and orchestration | dbt, Airflow, PyArrow |
| Machine learning | Isolation Forest, attention network, SHAP, MLflow |
| Serving | FastAPI, WebSocket, React, TypeScript, MapLibre |
| Operations | Docker Compose, Prometheus, Grafana, GitLab CI, gitleaks, Trivy |

## Engineering choices worth a look

- **No cluster needed.** One day of data (19 million rows) is cleaned in 71 seconds with 3.5 GB of memory, using PyArrow instead of Spark.
- **A better rule beats more alerts.** Rewriting the ship-to-ship transfer rule cut candidates from 14,341 to 524 on the day measured.
- **Reproducible without keeping the raw files.** A manifest stores the address and SHA-256 of each archive, so any day can be downloaded again and checked.
- **Failure taken seriously.** The live source once went silent with its connection still open. The service now reconnects after 10 minutes of silence, and Grafana raises an alert.
- **Decisions are written down:** see the [architecture decision records](docs/adr) (in French).

## Model results, and their limits

No real anomaly is labelled, so the models were compared on injected anomalies, over 4 time-ordered folds and 52 configurations.

| Model | Average precision | Alert stability on degraded data (Jaccard) |
|---|---|---|
| Isolation Forest | 0.507 | 0.91 |
| LSTM | 0.599 | 0.58 |
| LSTM + weather | 0.583 | 0.54 |
| **Attention** | **0.683** | **0.91** |

- These figures predate the fix of a bias in the test bench, and the comparison has yet to be rerun.
- Detecting injected anomalies does not prove that unknown behaviours are caught in the field.
- The models learned on Danish waters and do not transfer as is to the Horn of Africa, the area shown on the live map.
- A gap in the signal can come from receiver coverage rather than from the ship.

## Authors

Built by **Demba Ndiaye** ([@DembaN19](https://github.com/DembaN19)) and **Pierre Guillou** as the capstone project of the Big Data Engineer specialised master's at UTT (Université de technologie de Troyes), October to December 2026.
Slides, in French: [PDF](docs/soutenance/soutenance-ais.pdf) · [PowerPoint](docs/soutenance/soutenance-ais.pptx).

Data: contains data from the Danish Maritime Authority that is used in accordance with the conditions for the use of Danish public data. Weather: Open-Meteo, CC BY 4.0. Live AIS: aisstream.io. Academic, non-commercial use.

> **En français :** plateforme data temps réel et historique qui repère les navires au comportement inhabituel à partir des signaux AIS, et explique chaque alerte. Le guide technique ci-dessous est en français.

---

# Guide technique

## Architecture

Carte interactive de tout le code (composants, liens, parcours pas à pas : temps réel, dbt,
traitement d'un jour DMA, backfill / quotidien / rescore, modèles, profil de risque) : ouvrir
[`docs/architecture/explorer/index.html`](docs/architecture/explorer/index.html) dans un
navigateur. Le contenu vient de `architecture.js`, seul fichier à modifier quand le code change.

```text
AIS Provider / Fixture
        |
        v
 Python ingestion  -----> metrics
        |
        v
 Kafka: ais.positions.v1
        |
        +--------------------------+
        |                          |
        v                          v
 hot-state consumer          bronze writer
        |                          |
        v                          v
 PostgreSQL/PostGIS           Parquet
        |                    local / S3 / HDFS
        |                          |
        v                          v
 FastAPI <---- Redis Pub/Sub   dbt Core
        |                          |
        +------ WebSocket <--------+
        |
        v
 React + TypeScript + MapLibre

Airflow --> freshness / dbt build / data quality / features / ML
Prometheus --> API / pipeline metrics
Grafana --> dashboards
```

## Principes d'architecture

1. Kafka porte le flux événementiel continu.
2. Airflow orchestre les traitements planifiés et les contrôles ; il ne transporte pas chaque message AIS.
3. PostgreSQL/PostGIS est le **hot store** pour l'état courant et les requêtes carte.
4. Parquet sur filesystem/S3/HDFS est le durable historique dans le mode lake.
5. Snowflake est un backend analytique optionnel piloté par dbt.
6. Les sources AIS sont encapsulées derrière `AISProvider`.
7. Les contrats de données sont versionnés (`ais.positions.v1`).
8. Toute consommation est pensée pour être au minimum **at-least-once** et idempotente côté serving.
9. Le frontend ne connaît ni Kafka, ni HDFS, ni Snowflake.
10. Les décisions structurantes sont documentées dans `docs/adr/`.

## Périmètre métier initial

### Géographie

Zone opérationnelle initiale : mer Rouge, Bab-el-Mandeb, golfe d'Aden, approches de Djibouti et de Somalie. Les limites exactes doivent être validées par le métier et sont externalisées dans `config/geo/`.

### Utilisateurs

- supervision maritime ;
- analystes data ;
- responsables trafic/ports ;
- équipe projet / démonstration.

### KPI

- navires actifs ;
- navires par zone ;
- vitesse moyenne ;
- destinations ;
- ETA ;
- passages portuaires ;
- anomalies ;
- fraîcheur des données ;
- latence ingestion → carte ;
- Kafka consumer lag.

## Choix de stockage

### POC local

```text
PostgreSQL/PostGIS + MinIO/Parquet
```

### Serveur UTT

```text
PostgreSQL/PostGIS + HDFS ou S3-compatible + Airflow + dbt
```

### Cloud

```text
PostgreSQL/PostGIS (hot)
+
Snowflake (RAW/SILVER/MARTS)
+
dbt-snowflake
```

Le code métier reste indépendant du backend via les adapters de stockage.

## Versions de référence

- Python 3.11
- Node.js 22
- Airflow 3.3.2
- dbt Core 1.12.0
- dbt-postgres 1.11.0
- dbt-snowflake 1.12.0 (profil cloud optionnel)

Ces versions sont volontairement explicites pour rendre les builds reproductibles. Le dépôt peut évoluer via une mise à jour contrôlée des images et lockfiles.

## Démarrage local

### Prérequis

- Docker Desktop / Docker Engine + Compose
- Python 3.11+
- Node.js 22+ si développement frontend hors conteneur

### 1. Configuration

```bash
cp .env.example .env
python scripts/generate_env_secrets.py     # remplit chaque secret (aléatoire), .env en mode 600
```

`.env` est ignoré par Git. Compose refuse de démarrer s'il manque un secret : il n'existe aucun
mot de passe par défaut. Déploiement en production : [docs/security.md](docs/security.md).

### 2. Démarrer la plateforme

```bash
docker compose up --build -d
```

Services (en local, `compose.dev.yml` les publie sur 127.0.0.1 seulement ; en production,
seul le site web est publié) :

| Service | URL | Identifiants (`.env`) |
|---|---|---|
| Web (site, et API via `/api`) | http://localhost:5173 | `secrets/htpasswd` si `WEB_AUTH_REALM` n'est pas `off` |
| API directe | http://localhost:8000 (`/docs` hors production) | en-tête `X-Internal-Token: $WEB_API_TOKEN` |
| PostgreSQL | localhost:5432 | `ais` / `POSTGRES_PASSWORD` ; lecture seule `ais_api` / `API_DB_PASSWORD` |
| Redis | localhost:6379 | `REDIS_PASSWORD` |
| MinIO | http://localhost:9001 | `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` |
| Airflow | http://localhost:8080 | `AIRFLOW_ADMIN_USERNAME` / `AIRFLOW_ADMIN_PASSWORD` |
| MLflow | http://localhost:5000 | `admin` / `MLFLOW_ADMIN_PASSWORD` |
| Prometheus | http://localhost:9090 | |
| Grafana | http://localhost:3000 | `admin` / `GRAFANA_ADMIN_PASSWORD` |

Kafka n'est joignable que depuis le réseau interne (SASL, `ais` / `KAFKA_PASSWORD`).

### 3. Vérifier

```bash
curl http://localhost:8000/health/live
curl http://localhost:5173/api/v1/kpis       # via le proxy (l'API refuse les appels directs)
```

Le service `ingestion` génère des positions de démonstration et publie dans Kafka. Le `hot-state` les écrit dans PostgreSQL et publie les événements via Redis. Le frontend les reçoit via WebSocket.

### 4. Arrêter

```bash
docker compose down
```

Pour supprimer également les volumes :

```bash
docker compose down -v
```

## Développement local hors Docker

Backend :

```bash
python -m venv .venv
source .venv/bin/activate  # PowerShell: .venv\\Scripts\\Activate.ps1
pip install -e '.[dev]'
pytest
ruff check .
```

Frontend :

```bash
cd apps/web
npm install
npm run dev
```

dbt local :

```bash
cd dbt/ais_analytics
dbt deps
dbt debug --target postgres
dbt build --target postgres
```

## Structure

```text
apps/web/                   React TypeScript
services/ingestion/         acquisition + normalization
services/stream_processor/  Kafka consumers + serving
services/api/               REST + WebSocket
libs/ais_common/            contrats et observabilité
storage/                    adapters durable store
 dbt/ais_analytics/         transformations
 airflow/dags/              orchestration
infra/                      Docker, PostgreSQL, Kafka, monitoring
config/                     zones et environnements
docs/                       architecture, ADR, runbooks, KPI, issues
tests/                      unit/integration/e2e
scripts/                    outils développeur
```

## Flux de données détaillé

### Real-time

```text
Provider -> Pydantic -> Kafka -> hot-state -> PostgreSQL -> Redis -> WebSocket -> React
```

### Historical

```text
Kafka -> bronze-writer -> Parquet -> dbt staging -> intermediate -> marts
```

### Orchestration

```text
Airflow -> freshness -> dbt build -> data quality -> features -> reporting
```

## Robustesse

- validation schema avant publication ;
- `acks=all` + idempotence Kafka côté producteur ;
- commits Kafka manuels côté consumers ;
- retries avec backoff ;
- DLQ pour messages irrécupérables ;
- upsert idempotent par `event_id` ;
- contrôle de fraîcheur ;
- logs JSON ;
- Prometheus metrics ;
- health/readiness endpoints ;
- secrets via variables d'environnement / Secret Manager en production ;
- tests unitaires, intégration et data ;
- CI GitLab ;
- migrations SQL versionnées ;
- configuration et géométrie hors code.

## Sécurité

En production : TLS Kafka/Postgres/Redis, authentification API, JWT/OIDC, secrets via Vault/Secrets Manager, principe du moindre privilège, réseau privé, CORS explicite et rotation des credentials.

## Limites connues

- sans clé aisstream.io, le provider `fixture` génère des positions de démonstration ;
- le polygone fourni est une géométrie de cadrage et doit être remplacé par la frontière métier validée ;
- le service `bronze-writer` écrit de l'append-only : les doublons éventuels après crash sont dédupliqués dans Silver par `event_id` ;
- les modèles ML n'ont pas été évalués sur des anomalies réelles étiquetées (voir plus haut).
