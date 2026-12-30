# Services de la plateforme

Rôle de chaque service de `docker-compose.yml`, ce qu'on doit y trouver quand tout fonctionne,
et comment le vérifier. Toutes les commandes se lancent **depuis la racine du repo**, sinon
`docker compose` répond `no configuration file provided`.

## Vue d'ensemble

```
                     ┌──────────── bronze-writer ──► Parquet (MinIO s3://ais/bronze)
aisstream / fixture  │
   └─► ingestion ─► Kafka ── hot-state ──► PostgreSQL (serving.*) ──► api ──► web (carte)
                     │            └──────► Redis pub/sub ───────────► api /ws/ais
                     └─ DLQ (messages en erreur)

PostgreSQL (serving.*) ──► Airflow ──► dbt ──► PostgreSQL (analytics.*), features.*
ingestion / hot-state / bronze-writer / api ──► Prometheus ──► Grafana
```

Il y a deux chemins distincts :

- **Temps réel** (secondes) : ingestion → Kafka → hot-state → PostgreSQL / Redis → api → web.
  C'est ce qu'affiche la carte.
- **Batch** (toutes les 5 min ou toutes les heures) : Airflow lance dbt et des scripts qui
  produisent des tables d'analyse. Aucune page du frontend ne les lit pour l'instant.

| Service | Port hôte | Chemin |
|---|---|---|
| `ingestion` | — (métriques 9100 interne) | temps réel |
| `kafka`, `kafka-init` | 9092 | temps réel |
| `hot-state` | — (métriques 9101 interne) | temps réel |
| `bronze-writer` | — (métriques 9102 interne) | stockage durable |
| `postgres` | 5432 | temps réel + batch |
| `redis` | 6379 | temps réel |
| `api` | 8000 | temps réel |
| `web` | 5173 | temps réel |
| `minio` | 9000, 9001 | stockage Bronze (S3) |
| `airflow-*` | 8080 | batch |
| `prometheus` | 9090 | supervision |
| `grafana` | 3000 | supervision |

Tous les services qui tournent en continu ont `restart: unless-stopped` : un service qui plante est
relancé automatiquement (pas après un `docker compose stop` explicite). Les services `*-init`
s'exécutent une fois puis s'arrêtent.

**Fuseau horaire** : les données sont stockées et calculées en **UTC** (Kafka, partitions Bronze,
sessions PostgreSQL, agrégats journaliers dbt). Seul l'affichage est en **Europe/Paris**
(variable `AIS_TIMEZONE` pour changer) : horodatage des logs avec décalage explicite
(`2026-11-10T10:31:14.565+01:00`), Airflow (`default_timezone`), Grafana, `psql` dans le
conteneur `postgres` (`PGTZ`) et l'interface web, qui affiche l'heure de Paris quel que soit le
fuseau du navigateur. Les partitions Bronze `hour=HH` sont donc en heure UTC.

---

## Chemin temps réel

### `ingestion`

**Rôle** : récupère les positions AIS et les publie dans Kafka au format canonique
`AISPosition` (`libs/ais_common/schemas.py`).
Code : `services/ingestion/src/ais_ingestion/`.

**Source** : choisie par `AIS_PROVIDER` dans `.env` (voir [ADR-0005](adr/0005-source-ais.md)) :

- `fixture` : 25 navires de démo autour de Djibouti, sans réseau ;
- `aisstream` : flux réel aisstream.io (WebSocket, clé `AISSTREAM_API_KEY`), filtré sur la zone
  `config/geo/horn_of_africa.geojson`.

**Ce qu'on doit trouver** :

- dans les logs : `ingestion_started` avec le bon `provider`, puis `aisstream_connected` si la
  source est aisstream. L'ingestion n'écrit pas une ligne de log par message ;
- `aisstream_silent` si aisstream n'envoie rien pendant `AISSTREAM_SILENCE_TIMEOUT_SECONDS`
  (600 s par défaut) : la connexion est alors fermée puis rouverte ;
- dans les métriques : `ais_events_received_total{source="..."}` et `ais_events_published_total`
  qui augmentent, `ais_events_invalid_total` qui reste à 0.

```bash
docker compose logs --tail=30 ingestion
docker compose exec ingestion python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:9100').read().decode())" | grep '^ais_events'
# PowerShell : remplacer `| grep '^ais_events'` par `| Select-String "^ais_events"`
```

> Le compteur `ais_events_received_total{source=...}` n'apparaît qu'après le premier message
> reçu. Avec aisstream, le débit sur la zone est faible : quelques positions par minute.

### `kafka` et `kafka-init`

**Rôle** : bus d'événements entre l'ingestion et les consommateurs. `kafka-init` crée les
topics puis s'arrête : un statut `exited (0)` est normal.

**Ce qu'on doit trouver** :

| Topic | Partitions | Contenu |
|---|---|---|
| `ais.positions.v1` | 6 | positions valides publiées par l'ingestion, clé = MMSI |
| `ais.positions.dlq.v1` | 3 | messages que `hot-state` n'a pas réussi à traiter (header `error`) |

La rétention est de 72 h. Les données (topics, offsets des consumer groups) sont dans le volume
`kafka_data` : un `docker compose down` ne perd pas les messages encore non consommés.

```bash
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server localhost:9092 --topic ais.positions.v1 --from-beginning --max-messages 3
# messages en erreur :
docker compose exec kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server localhost:9092 --topic ais.positions.dlq.v1 --from-beginning --max-messages 3 \
  --property print.headers=true
```

### `hot-state`

**Rôle** : consomme `ais.positions.v1` et pour chaque position :

1. calcule la zone (`config/geo/zones.geojson`) ;
2. insère l'événement dans `serving.vessel_position_events` et met à jour la dernière position
   du navire dans `serving.vessel_current` ;
3. publie la position sur Redis (canal `ais.positions`) pour le WebSocket.

En cas d'erreur, le message part dans la DLQ et le traitement continue.
Code : `services/stream_processor/src/ais_processor/consumer.py`.

**Ce qu'on doit trouver** : des logs `Joined group 'ais-hot-state'` et aucun
`hot_state_event_failed`.

```bash
docker compose logs --tail=30 hot-state
```

### `bronze-writer`

**Rôle** : consomme le même topic avec son propre consumer group et archive les positions brutes
en Parquet. C'est la couche **Bronze**, rejouable, indépendante de PostgreSQL. Il écrit par lots
de 250 positions ou toutes les 5 s.
Code : `services/stream_processor/src/ais_processor/bronze_writer.py`, `storage/`.

**Ce qu'on doit trouver** : dans MinIO, des objets
`ais/bronze/year=YYYY/month=MM/day=DD/hour=HH/part-<uuid>.parquet` (bucket `ais`, visible dans
la console http://localhost:9001). Le `docker-compose.yml` impose `STORAGE_BACKEND=minio` pour ce
service ; `STORAGE_BACKEND=local` reste possible hors Docker (dossier `STORAGE_URI`).

```bash
docker compose exec minio sh -c 'mc alias set local http://localhost:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null && mc ls --recursive local/ais/bronze | head'
```

La console MinIO ne prévisualise pas le Parquet. Pour lire les fichiers en SQL :
`make duckdb-ui` (DuckDB installé : `brew install duckdb`) ouvre l'interface DuckDB sur
http://localhost:4213 avec le compte **`ais-reader`, en lecture seule** sur le bucket `ais`
(écrire ou supprimer est refusé, HTTP 403). Le mot de passe (`MINIO_READER_PASSWORD`) est lu dans
`.env` et passé par l'environnement, jamais en ligne de commande ; le port de l'API MinIO suit
`MINIO_API_PORT`. Deux macros sont prêtes :

```sql
SELECT day, count(*) FROM cold() GROUP BY day ORDER BY day;   -- archive froide, un fichier par jour
SELECT * FROM bronze() LIMIT 20;                              -- 24 dernières heures
SELECT * FROM read_parquet('s3://ais/gold_ml/**/*.parquet') LIMIT 20;  -- tout le bucket est lisible
```

**Stockage chaud / froid** : `ais/bronze/` ne garde que les **24 dernières heures** (chaud :
petits fichiers `zstd` rapides à écrire). Une fois par jour, le DAG `ais_bronze_cold_storage`
(`storage/cold_tier.py`) prend chaque heure entièrement passée depuis plus de 24 h et fusionne ses
fichiers dans **un seul fichier par jour** `ais/cold/year=…/month=…/day=DD/part-cold.parquet`
(une heure du flux est trop petite pour bien se compresser ; les heures d'un jour y arrivent en
deux passages, le second fusionne dans le fichier du premier), dédupliqué par `event_id`,
trié par `mmsi` puis `observed_at`, compressé en **zstd niveau 19** (taux proche de brotli 11 et
meilleur que gzip, lecture bien plus rapide), vérifie le nombre de lignes, puis supprime les
fichiers chauds. Relancer est sans risque : un fichier froid existant est fusionné (arrivées
tardives), sans doublon. Hors Docker :

```bash
python -m storage.cold_tier --backend local --uri ./data/bronze            # -> ./data/cold
python -m storage.cold_tier --backend minio --uri s3://ais/bronze --codec gzip  # gzip / brotli possibles
```

### `postgres` (PostGIS)

**Rôle** : base `ais`. Le schéma est créé au premier démarrage par
`infra/postgres/migrations/001_initial.sql`.

**Ce qu'on doit trouver** :

| Schéma.table | Écrit par | Contenu |
|---|---|---|
| `serving.vessel_position_events` | hot-state | historique de toutes les positions |
| `serving.vessel_current` | hot-state | dernière position par navire (MMSI), avec géométrie PostGIS |
| `analytics.*` | dbt (via Airflow) | tables d'analyse, voir plus bas |
| `features.vessel_recent_features` | Airflow `ais_ml_features` | features ML sur 15 min |

```bash
docker compose exec postgres psql -U ais -d ais -c "select count(*), max(observed_at) from serving.vessel_current;"
docker compose exec postgres psql -U ais -d ais -c "\dt serving.*"
```

> La migration ne s'exécute qu'à la création du volume. Pour repartir de zéro :
> `docker compose down -v` (efface toutes les données).

### `redis`

**Rôle** : diffusion temps réel (pub/sub). hot-state publie chaque position sur le canal
`ais.positions`, et l'api la relaie aux navigateurs connectés au WebSocket. Rien n'est stocké.

```bash
docker compose exec redis redis-cli subscribe ais.positions   # Ctrl+C pour quitter
```

### `api`

**Rôle** : API FastAPI lue par le frontend. Elle lit `serving.*` dans PostgreSQL et relaie
Redis en WebSocket.
Code : `services/api/src/ais_api/`. Documentation interactive : http://localhost:8000/docs (dev seulement : masquée quand `APP_ENV=production`). Contrôles de sécurité : `security.py` (jeton du proxy, origine et plafond du WebSocket, vérifications au démarrage).

| Endpoint | Contenu |
|---|---|
| `GET /health/live`, `/health/ready` | vivant / base joignable |
| `GET /api/v1/vessels/active?freshness_minutes=15` | navires vus dans les N dernières minutes |
| `GET /api/v1/vessels/{mmsi}` et `/track?hours=24` | détail et trace d'un navire |
| `GET /api/v1/kpis` | KPI temps réel (actifs, vitesse moyenne, fraîcheur…) |
| `GET /api/v1/zones` et `/zones/{id}` | catalogue des zones filtrables (zone opérationnelle, zones métier, 285 ZEE mondiales) et Feature GeoJSON d'une zone |
| `GET /api/v1/anomalies` | anomalies C01–C15 calculées par dbt (`analytics.fct_anomaly_events`) |
| `GET /api/v1/analytics/*` | marts dbt pour le tableau de bord : `dashboard`, `anomalies`, `kpi-events`, `risk-scores`, `traffic`, `active-vessels`, `speed`, `port-calls`, `port-traffic`, `destinations`, `eta`, `feed-quality`, `vessels/{mmsi}` ; 503 tant que dbt n'a pas tourné |
| `WS /ws/ais` | positions en direct |
| `GET /metrics` | métriques Prometheus |

```bash
curl "http://localhost:8000/api/v1/vessels/active?freshness_minutes=1440"
# PowerShell : utiliser curl.exe
```

### `web`

**Rôle** : frontend React + MapLibre servi par nginx sur http://localhost:5173 ; ce nginx est aussi le seul point d'entrée de la plateforme (authentification, en-têtes de sécurité, limites de débit, relais `/api` et `/ws` vers l'API : `apps/web/nginx/default.conf.template`). Au chargement, il
affiche les navires vus dans les **15 dernières minutes**, puis met la carte à jour en direct
via le WebSocket.
Code : `apps/web/`.

Deux onglets : **Carte** (temps réel) et **Analytique** (http://localhost:5173/#analytique),
le tableau de bord des KPI calculés par dbt : synthèse, trafic par zone, navires à risque,
répartition par type et pavillon, anomalies, escales, destinations, ETA et qualité du flux.
Cliquer un navire l'affiche sur la carte avec son risque et ses dernières anomalies.
L'onglet affiche un message tant que le DAG `ais_transformations` n'a pas tourné.

**Filtre de zone** (en-tête) : un champ de recherche et une liste pour choisir la zone affichée,
par défaut la zone opérationnelle Corne de l'Afrique. Au choix : les zones métier
(`config/geo/zones.geojson`), l'une des **285 ZEE** du monde (`config/geo/world_eez.geojson`) ou
« Monde entier ». La zone est tracée et cadrée sur la carte ; seuls les navires à l'intérieur
(liste initiale et flux WebSocket) sont affichés, le badge indique `dans la zone / reçus`.
Le même filtre s'applique à l'onglet **Analytique** (paramètre `zone` des endpoints
`/api/v1/analytics/*`, test PostGIS `ST_Intersects`) : anomalies et KPI par leur position, navires
(synthèse, types/pavillons, risques, destinations, ETA) par leur **dernière position connue**
(`dim_vessel`), arrivées par la position du port. Le trafic horaire lit `fct_zone_traffic` pour une
zone métier et est recalculé depuis `fct_vessel_position` (sans temps de présence) pour une ZEE ou la
zone opérationnelle. Seule la qualité du flux reste globale (mention dans l'onglet).
Le filtre ne change pas l'abonnement de l'ingestion : une zone hors de la bbox ingérée
(`config/geo/horn_of_africa.geojson`) reste vide.

`world_eez.geojson` est dérivé de Marine Regions World EEZ v12 (Flanders Marine Institute 2023,
CC-BY 4.0, https://doi.org/10.14284/632), simplifié (~2 km, îles < 0,05 °² comblées) pour
l'affichage et le filtrage, sans valeur juridique. Le régénérer :
`uv run python scripts/build_world_eez.py <chemin>/World_EEZ_v12_20231025_gpkg/eez_v12.gpkg`.

**À savoir** :

- la carte s'ouvre sur le golfe d'Aden. Avec aisstream, beaucoup de positions arrivent du canal
  de Suez, d'Israël ou du golfe Persique : il faut dézoomer ;
- les URL de l'api sont figées au build (`VITE_API_URL`, `VITE_WS_URL`). Si la page est ouverte
  depuis une autre machine que l'hôte Docker, il faut les changer et reconstruire `web`.

---

## Stockage objet

### `minio`

**Rôle** : stockage compatible S3 de la couche Bronze. Le service `minio-init` crée le bucket
`ais` au démarrage (le bronze writer ne crée pas de bucket). Console : http://localhost:9001
(dev), identifiants `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD` du `.env` (aucun défaut). Le root
ne sert qu'à `minio-init`, qui crée un compte par écrivain : `ais-bronze` (préfixe `bronze/`
seulement, pour le bronze writer) et `ais-pipeline` (bucket `ais`, pour Airflow). Politiques :
`infra/minio/*.json`.

---

## Chemin batch

### Airflow (`airflow-db`, `airflow-init`, `airflow-api`, `airflow-scheduler`, `airflow-dag-processor`)

**Rôle** : planifie les traitements batch. Interface : http://localhost:8080, identifiants
`AIRFLOW_ADMIN_USERNAME` / `AIRFLOW_ADMIN_PASSWORD` du `.env` (obligatoire, aucun défaut).

| Service | Rôle |
|---|---|
| `airflow-db` | base de métadonnées Airflow (séparée de `ais`) |
| `airflow-init` | migre la base puis s'arrête (`exited (0)` normal) |
| `airflow-api` | interface web + API d'exécution des tâches |
| `airflow-scheduler` | déclenche les DAG et exécute les tâches (LocalExecutor) |
| `airflow-dag-processor` | lit les fichiers `airflow/dags/`. Sans lui, aucun DAG n'apparaît (Airflow 3) |

**DAG** (`airflow/dags/`). `ais_transformations` démarre dès son premier déploiement ; les
autres sont **en pause à la création**. Un DAG déjà enregistré garde son état : s'il était en
pause, l'activer une fois dans l'interface.

| DAG | Fréquence | Action | Sortie |
|---|---|---|---|
| `ais_transformations` | 5 min | `dbt seed`, puis par couche (tags dbt) `silver` → `intermediate` → `detectors` → `marts` : un `dbt run` par couche, ses tests en parallèle de la couche suivante | tables `analytics.*` (onglet Analytique) |
| `ais_full_refresh` | manuel | `dbt build --full-refresh` | reconstruction complète (panne > 48 h, seuils, seeds ports) |
| `ais_quality` | 5 min | `scripts/check_freshness.py` : dernière position < 120 s | tâche verte ou rouge |
| `ais_ml_features` | 1 h | `scripts/build_features.py` | `features.vessel_recent_features` |
| `ais_bronze_cold_storage` | 1/jour (03:00) | `python -m storage.cold_tier` : heures Bronze > 24 h compactées en zstd 19, un fichier par jour | `s3://ais/cold/…/day=DD/part-cold.parquet` |

> Avec aisstream, `ais_quality` échoue souvent : la source envoie peu de positions sur la zone.
> C'est un faux positif.

```bash
docker compose logs --tail=40 airflow-scheduler airflow-dag-processor
```

Un test en échec (tâche `test_<couche>` rouge) n'empêche pas les couches suivantes de se construire : le tableau de bord reste à jour, le test signale un problème de données.

### dbt (`dbt/ais_analytics/`)

Ce n'est pas un service : dbt est installé dans l'image Airflow et lancé par
`ais_transformations`. Il lit `serving.*` et écrit dans le schéma `analytics` les KPI de
`KPI_metier.md`. Le détail KPI par KPI, la matérialisation (incrémentale ou reconstruction
complète) et les règles d'exploitation sont dans
[`docs/kpis/couverture-kpi-marts.md`](kpis/couverture-kpi-marts.md).

| Table | Contenu |
|---|---|
| `silver_ais_positions`, `int_position_segments` | positions nettoyées, trajectoires reconstruites |
| `fct_anomaly_events` | événements des critères C01–C15 |
| `fct_kpi_events`, `mart_risk_scores` | KPI pêche INN / narcotrafic / sanctions et scores de risque |
| `dim_vessel` | référentiel navires et profil de risque |
| `mart_active_vessels`, `mart_speed_stats`, `fct_zone_traffic`, `mart_destinations`, `mart_eta`, `fct_port_calls`, `mart_feed_quality` | KPI de situation S01–S07 |
| `mart_dashboard_kpis` | synthèse sur une ligne |

Les tables incrémentales ne recalculent que les dernières 48 h (`incremental_reprocess_hours`).
Après une panne plus longue ou un changement de seuils : `dbt build --full-refresh`.

```bash
# lancer dbt à la main
docker compose exec airflow-scheduler bash -lc "cd /opt/ais/dbt/ais_analytics && dbt build --profiles-dir . --target postgres"
# voir le résultat
docker compose exec postgres psql -U ais -d ais -c "\dt analytics.*"
```

---

## Supervision

### `prometheus`

**Rôle** : collecte les métriques toutes les 10 s (`infra/monitoring/prometheus.yml`) de `api`,
`ingestion`, `hot-state` et `bronze-writer`. Sur http://localhost:9090, dans **Status → Targets**,
les 4 cibles doivent être `UP`.

Requêtes utiles : `rate(ais_events_received_total[5m])`, `ais_events_failed_total`,
`ais_websocket_clients`, `histogram_quantile(0.95, rate(ais_ingestion_latency_seconds_bucket[5m]))`.

### `grafana`

**Rôle** : tableaux de bord sur http://localhost:3000 (`admin` / `GRAFANA_ADMIN_PASSWORD` du
`.env` ; inscription et accès anonyme désactivés).
La datasource Prometheus et les alertes sont provisionnées depuis `infra/monitoring/grafana/`.
**Aucun dashboard n'est provisionné pour l'instant.**

**Alerte** « Aucune position AIS depuis 15 min » (*Alerting > Alert rules*, dossier `AIS`) : elle
se déclenche aussi quand `ingestion` est arrêté. Aucun envoi (Slack, e-mail) n'est configuré : elle
n'est visible que dans Grafana.

---

## Diagnostic rapide

Suivre la chaîne dans l'ordre et s'arrêter à la première étape vide :

1. métriques `ingestion` qui augmentent ;
2. messages dans `ais.positions.v1` ;
3. `hot-state` sans `hot_state_event_failed`, DLQ vide ;
4. lignes dans `serving.vessel_current` ;
5. réponse non vide de `/api/v1/vessels/active?freshness_minutes=1440` ;
6. points sur la carte (dézoomer, recharger).

Pour isoler la source, `AIS_PROVIDER=fixture` puis
`docker compose up -d --force-recreate ingestion` : 25 navires doivent apparaître autour de
Djibouti en quelques secondes.
