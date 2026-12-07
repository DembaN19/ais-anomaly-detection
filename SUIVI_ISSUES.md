# Suivi des issues — AIS Horn of Africa

Fichier de pilotage : **lire seulement la section « En cours » et l'issue ciblée**, pas tout le repo.
Source : issues GitLab ouvertes au 2026-10-25 (#3 → #36). #1 et #2 sont fermées (cadrage, KPI).

## Légende

- `[ ]` / `[x]` sur le titre = issue fermée (MR mergée dans `main`).
- `[ ]` / `[x]` sur une sous-tâche = fait + vérifié en local.
- Existant : 🟡 squelette présent à valider/compléter · ⬜ rien · 🔴 bug connu.

## Workflow par issue (Definition of Done)

1. Branche `<iid>-<slug>` depuis `main` à jour (ex. `27-detection-anomalies`).
2. Test qui échoue d'abord (bug fix) / tests du comportement ajouté.
3. Vérifier **tous** les jobs CI en local avant push (env Python : `uv sync --extra dev -p 3.11`,
   puis préfixer par `uv run` ; toute dépendance via `uv add`, `uv.lock` commité) :
   `ruff check . && ruff format --check .` · `pytest` · `cd apps/web && npm run build` ·
   `cd dbt/ais_analytics && dbt parse --profiles-dir . --target postgres` · build Docker.
4. Commit conventionnel en français, `(#iid)` dans le titre, MR avec `Closes #iid`.
5. Cocher ici + noter une ligne dans le journal en bas.

## En cours

- [x] MR lint ruff + types Vite mergée dans `main` (acc9f31).
- [ ] MR `fix/ci-ruff-lint` (retrait `.env.example`, suivi, `sqlalchemy[asyncio]`, `uv.lock`) → à merger.

**Prochaine issue :** _à choisir_

---

## Phase 1 — Source & modèle de données

### [ ] #3 — Étudier les sources AIS
Existant : 🟡 seul l'adaptateur `fixture` existe (`services/ingestion/src/ais_ingestion/adapters/`).
- [x] Comparatif des sources (AISHub, aisstream.io, MarineTraffic, Spire, etc.) : coût, fréquence, couverture Corne de l'Afrique, CGU
- [x] Choix argumenté documenté (ADR `docs/adr/0005-source-ais.md`)

### [ ] #4 — Définir la zone géographique
Existant : 🟡 `config/geo/horn_of_africa.geojson`, `config/geo/zones.geojson`.
- [ ] Vérifier bbox + zones : Djibouti, Berbera, Aden, Bab-el-Mandeb, mer Rouge, golfe d'Aden
- [ ] Documenter les limites retenues (README ou `docs/`)

### [ ] #5 — POC récupération AIS
Dépend de : #3.
- [x] Client pour la source retenue (nouvel adaptateur derrière `AISProvider`)
- [ ] Sauvegarde d'un échantillon JSON (hors git si volumineux)
- [x] Test unitaire du parsing (mock HTTP/WebSocket)

### [ ] #6 — Concevoir le schéma AIS
Existant : 🟡 `libs/ais_common/schemas.py` (`AISPosition`), `tests/unit/test_schema.py`.
- [ ] Vérifier la présence des champs : MMSI, IMO, nom, lat, lon, vitesse, cap, heading, type, destination, ETA, timestamp, source
- [ ] Tests de validation (bornes lat/lon, MMSI à 9 chiffres, vitesse)

### [ ] #10 — Définir le format des événements
Existant : 🟡 `docs/data-contract/ais-position-v1.json`.
- [ ] Contrat aligné sur `AISPosition` (test qui compare le JSON Schema au modèle pydantic)
- [ ] Champs obligatoires / optionnels documentés

## Phase 2 — Ingestion & streaming

### [ ] #7 — Mettre en place le dépôt GitLab
- [ ] README : conventions Git (branches, commits, MR)
- [ ] Protection de `main` (réglage GitLab, à faire dans l'UI)
- [ ] `.gitignore` : `dbt/ais_analytics/logs/`, `*.egg-info`, `node_modules`, `dist`

### [ ] #8 — Développer le service d'ingestion
Existant : 🟡 `services/ingestion/` (main, ports, adapters fixture + kafka).
- [ ] Retries (tenacity) + gestion d'erreurs explicite
- [ ] Logs structurés + timestamps `ingested_at`
- [ ] Tests unitaires (provider mocké)

### [ ] #9 — Mettre en place Kafka
Existant : 🟡 `docker-compose.yml` (kafka, kafka-init), `adapters/kafka.py`.
- [ ] Topic `ais.positions.v1` créé au démarrage (clé = MMSI)
- [ ] Vérification de bout en bout : fixture → topic (smoke test)

### [ ] #11 — Gérer la déduplication
Existant : 🟡 `ON CONFLICT (event_id) DO NOTHING` dans `hot_store.py` ; dédup dbt silver.
- [ ] `event_id` déterministe (MMSI + timestamp + position) documenté
- [ ] Test : deux messages identiques → une seule ligne

## Phase 3 — Stockage & qualité

### [ ] #12 — Stockage RAW / Bronze
Existant : 🟡 `storage/` (local / S3 / HDFS Parquet), `bronze_writer.py`.
- [ ] Métadonnées source + `ingested_at` présentes dans le Parquet
- [ ] Test de `local_parquet` (écriture puis relecture, sur `tmp_path`)

### [ ] #13 — Stockage Silver
Existant : 🟡 `dbt/ais_analytics/models/silver/silver_ais_positions.sql`.
- [ ] Nettoyage + typage : coordonnées, vitesse, cap, dates, identifiants
- [ ] Tests dbt associés

### [ ] #14 — Partitionnement des données
Existant : 🟡 partitions `year/month/day/hour` dans `storage/*`, `docs/architecture/storage.md`.
- [ ] Décider date seule vs date + zone, documenter
- [ ] Test du chemin de partition

### [ ] #15 — Data Quality AIS
Existant : 🟡 `tests/assert_no_impossible_speed.sql`, `scripts/check_freshness.py`, DAG `ais_quality.py`.
- [ ] Contrôles : lat/lon valides, MMSI présent, vitesse plausible, timestamp cohérent
- [ ] Échec visible (DAG Airflow en échec + métrique)

## Phase 4 — Analytics (dbt / Spark)

### [ ] #16 — Modèle analytique navires
Existant : 🟡 `marts/dim_vessel.sql`, `marts/fct_vessel_position.sql`.
- [ ] Dimensions/faits validés + tests `unique`/`not_null` dans `schema.yml`

### [ ] #17 — Modèles dbt staging
Existant : 🟡 `staging/stg_vessel_position_events.sql`, `sources.yml`.
- [ ] Staging propre à partir des données nettoyées + tests

### [ ] #18 — Marts trafic maritime
Existant : 🟡 `fct_traffic_hourly`, `fct_zone_traffic`, `mart_dashboard_kpis`.
- [x] Trafic par zone, port, navire, destination, période
- [x] Tests dbt

### [ ] #19 — Pipeline temps réel Spark
Existant : 🟡 `services/spark_streaming/src/main.py` (référence, optionnel).
- [ ] Étude : utile ou non vs le consumer Python (ADR)
- [ ] Si oui : agrégations Structured Streaming + doc de lancement

## Phase 5 — API & frontend

### [ ] #20 — API backend FastAPI
Existant : 🟡 `services/api/` (navires actifs, détail, track, KPI, anomalies).
- [x] Corriger le démarrage (dépendance `sqlalchemy[asyncio]`)
- [ ] Tests API avec `httpx.AsyncClient` (repositories mockés)

### [ ] #21 — WebSocket temps réel
Existant : 🟡 `services/api/src/ais_api/ws_manager.py` (Redis Pub/Sub), `connectAIS` côté web.
- [ ] Test du hub (connexion, diffusion, déconnexion)

### [ ] #22 — Frontend React TypeScript
Existant : 🟡 `apps/web/` (App, store zustand, composants).
- [ ] Structure pages/composants validée, build CI vert

### [ ] #23 — Carte temps réel
Existant : 🟡 `apps/web/src/components/Map.tsx` (MapLibre).
- [ ] Position, cap, vitesse visibles ; mise à jour via WebSocket

### [ ] #24 — Fiche navire
Existant : 🟡 `apps/web/src/components/VesselPanel.tsx`.
- [ ] MMSI, nom, type, vitesse, destination, ETA, dernière position au clic

### [ ] #25 — Historique des trajectoires
Existant : 🟡 `GET /api/v1/vessels/{mmsi}/track` (non branché côté web).
- [ ] Appel API + tracé de la trajectoire sur la carte, choix de la période

### [ ] #29 — Dashboard KPI
Existant : 🟡 `apps/web/src/components/Kpis.tsx`, `/api/v1/kpis`.
- [x] Trafic, navires actifs, zones, destinations, ETA, anomalies (cf. `KPI_metier.md`) — onglet Analytique, API `/api/v1/analytics/*`

## Phase 6 — ML (cœur du sujet : détection d'anomalies)

### [ ] #27 — Détection d'anomalies
Existant : 🟡 `services/ml/src/ais_ml/anomaly.py` (règle vitesse) ; `/api/v1/anomalies` fait sa propre requête SQL.
- [x] Règles : arrêt prolongé, variation de vitesse, trajectoire inhabituelle, déviation (C01–C15 dans dbt)
- [ ] Brancher `ais_ml` dans l'API / Airflow (supprimer la duplication) — `/api/v1/anomalies` lit désormais dbt ; `ais_ml` reste à brancher ou retirer
- [ ] Tests paramétrés par type d'anomalie
- [x] KPI anomalies alignés sur `KPI_metier.md` (cf. `docs/kpis/couverture-kpi-marts.md`)

### [ ] #26 — Prédiction ETA
Existant : 🟡 `services/ml/src/ais_ml/eta.py` (baseline distance/vitesse).
- [ ] Baseline testée + métrique d'erreur (MAE) sur historique
- [ ] Modèle entraîné si données suffisantes

### [ ] #28 — Prévision du trafic
Existant : 🟡 `services/ml/src/ais_ml/traffic.py` (moyenne mobile).
- [ ] Prévision par zone/port sur heures/jours + évaluation

## Phase 7 — Industrialisation

### [ ] #30 — Tests automatisés
Existant : 🟡 4 tests unitaires, couverture ~0 % sur `services/`.
- [ ] Tests API, pipeline, dbt/Data Quality
- [ ] Seuil de couverture dans la CI (`--cov-fail-under`)

### [ ] #31 — CI/CD GitLab
Existant : 🟡 `.gitlab-ci.yml` (lint, test, frontend, dbt, image API).
- [ ] Build des autres images (ingestion, stream_processor, web)
- [ ] `ruff format --check` dans le job lint
- [ ] Déploiement selon l'environnement

### [ ] #32 — Dockerisation
Existant : 🟡 Dockerfiles api / ingestion / stream_processor / web + `docker-compose.yml`.
- [ ] `docker compose up` de bout en bout vérifié (healthchecks)

### [ ] #33 — Monitoring
Existant : 🟡 `libs/ais_common/observability.py`, `infra/monitoring/prometheus.yml`, Grafana dans compose.
- [ ] Métriques : latence ingestion, lag Kafka, nb événements, erreurs, fraîcheur
- [ ] Dashboard Grafana provisionné

### [ ] #34 — Sécurité et secrets
Existant : 🟡 `docs/security.md` ; `.env.example` retiré du repo (choix du 2026-10-25).
- [ ] Documenter les variables `.env` attendues sans fichier versionné
- [ ] Variables CI masquées/protégées, aucun credential dans le repo

### [ ] #35 — Documentation architecture
Existant : 🟡 `docs/architecture/`, `docs/adr/0001` → `0004`.
- [ ] Mise à jour finale : flux, choix, limites (ADR source AIS, Spark)

### [ ] #36 — Préparer démonstration finale
Existant : ⬜ `scripts/smoke_test.py` est cité dans `docs/issues/issue-mapping.md` mais absent.
- [ ] Scénario : AIS → Kafka → traitement → API → carte → anomalie/prédiction
- [ ] Script smoke test + runbook de démo

### [ ] #38 — Zones mondiales (ZEE) filtrables + stockage froid Bronze > 24 h
Branche `38-zones-monde-stockage-froid`.
- [x] `scripts/build_world_eez.py` → `config/geo/world_eez.geojson` (285 ZEE, 3,1 Mo, géométries valides)
- [x] API `GET /api/v1/zones`, `/zones/{id}` ; front : sélecteur de zone, contour + cadrage, filtre des navires
- [x] Filtre de zone aussi sur l'onglet Analytique (paramètre `zone` des `/api/v1/analytics/*`, PostGIS)
- [x] `storage/cold_tier.py` (zstd 19, une partition = un fichier, idempotent) + DAG `ais_bronze_cold_storage` (1/jour)
- [ ] MR mergée

### [ ] Gold ML DMA (cahier des charges v2)
Suivi détaillé par étape : `docs/architecture/gold-ml-audit-et-plan.md` §5. Branche `feat/gold-ml-suite`.
- [x] Étapes 0–1 : audit, décisions D1–D4, sources vérifiées (`docs/cdc-v2/`)
- [x] Pipeline Bronze → Silver → Gold → événements → Postgres, DAGs backfill / quotidien
- [x] Source vérifiée par défaut, ZIP non conservé (D3), couche météo Open-Meteo
- [x] Benchmark réel d'une journée (plan §5.1) : débit OK ; stockage traité (purge du détail) ; STS filtré (16 k → 3,7 k non exclus)
- [x] Référentiels sanctions + rapprochement IMO / MMSI / nom + revue humaine
- [x] Sortie par navire à dimensions séparées + KPI (`ml.vessel_risk_profile`, `ml.kpi_*`)
- [x] Modèles (Isolation Forest, LSTM / attention), SHAP, artefacts versionnés, MLflow
- [x] API `/api/v1/ml` + onglet « Gold ML »
- [ ] Exécuter le runbook « Lancer le Gold ML complet » (backfill, sanctions, entraînement, épinglage) sur une meilleure connexion
- [x] Valider le démarrage Docker complet (image Airflow avec torch, service MLflow)

---

## Journal

| Date | Issue | MR / commit | Note |
|---|---|---|---|
| 2026-10-25 | CI | `fix/ci-ruff-lint` | Lint ruff corrigé + `vite-env.d.ts` ; tous les jobs verts en local |
| 2026-10-25 | #34 | `fix/ci-ruff-lint` | `.env.example` retiré du repo ; README adapté |
| 2026-10-25 | #20 | `fix/ci-ruff-lint` | `sqlalchemy[asyncio]` (greenlet) + test d'import des services + `uv.lock` |
| 2026-11-13 | #38 | `38-zones-monde-stockage-froid` | ZEE mondiales filtrables + stockage froid ; ruff, pytest (73), build front, images api/airflow OK en local |
| 2026-11-14 | #38 | `38-zones-monde-stockage-froid` | Filtre de zone sur l'analytique (API `zone` + PostGIS) ; requêtes vérifiées sur la base locale ; ruff, pytest (85) |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Source DMA vérifiée par défaut, ZIP non conservé (D3), empreintes S3, couche météo ERA5 + Marine ; ruff, pytest (160) |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Snapshots UK / OFAC / OpenSanctions, rapprochement explicable, revue humaine, DAG `ais_referentials` ; ruff, pytest (172) |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Modèles + SHAP + registre + MLflow ; extra `ml` ; ruff, pytest (183) ; Docker non testé |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Benchmark 2025-03-01 : 71 s Silver, 3,5 Go RAM, Gold 389 Mo/jour, 16 k candidats STS |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | STS : exclusion marquée statut + zones portuaires (16 352 → 3 747 non exclus sur le 2025-03-01) |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Purge du détail des jours complets (compact seulement), rejeu depuis l'archive ; pytest (190) |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Profil par navire à dimensions séparées + KPI quotidiens et sanctions ; pytest (193) |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | API `/api/v1/ml` + onglet Gold ML ; pytest (200), vitest (20), build front OK |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Builds Docker robustes (cache, retries), image MLflow locale, procédure de lancement au runbook ; pytest (201) ; build Airflow/MLflow non terminé au push |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | MR ouverte vers `main` |
| 2026-12-06 | Gold ML | `feat/gold-ml-suite` | Pile Docker complète vérifiée (Airflow + ML, API, front, MLflow, MinIO) |
