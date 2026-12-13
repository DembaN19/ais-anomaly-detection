# AIS Horn of Africa Platform — Complete Reference Implementation

Plateforme data temps réel pour le suivi AIS dans la Corne de l'Afrique.

> **Statut** : référence de développement/POC industrialisable. Le flux local est entièrement démontrable avec le provider `fixture`. Le branchement à un fournisseur AIS réel reste un adaptateur à configurer.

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

Créer un fichier `.env` à la racine (ignoré par Git, jamais commité) avec les variables
attendues par `docker-compose.yml` et les `config.py` des services (Kafka, PostgreSQL, Redis,
stockage, API, Airflow).

### 2. Démarrer la plateforme

```bash
docker compose up --build -d
```

Services :

| Service | URL |
|---|---|
| API | http://localhost:8000 |
| API docs | http://localhost:8000/docs |
| Web | http://localhost:5173 |
| Kafka | localhost:9092 |
| PostgreSQL | localhost:5432 |
| Redis | localhost:6379 |
| MinIO | http://localhost:9001 |
| Airflow | utilise  |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 |

### 3. Vérifier

```bash
curl http://localhost:8000/health/live
curl http://localhost:8000/api/v1/kpis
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

- `fixture` est utilisé pour la démonstration sans provider AIS réel ;
- le polygone fourni est une géométrie de cadrage et doit être remplacé par la frontière métier validée ;
- le service `bronze-writer` écrit de l'append-only : les doublons éventuels après crash sont dédupliqués dans Silver par `event_id` ;
- la prédiction ETA et les modèles ML sont scaffoldés mais ne doivent pas être considérés comme validés sans données et évaluation métier.
