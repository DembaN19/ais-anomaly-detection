# Mapping des 36 issues GitLab

| # | Issue | Implémentation / livrable |
|---:|---|---|
| 01 | Cadrage du projet | `docs/issues/01-cadrage.md` |
| 02 | Définir les KPI métier | `docs/kpis/catalogue.md` |
| 03 | Étudier les sources AIS | `services/ingestion/src/ais_ingestion/adapters/` |
| 04 | Définir la zone géographique | `config/geo/` |
| 05 | POC récupération AIS | `services/ingestion/` |
| 06 | Concevoir le schéma AIS | `libs/ais_common/schemas.py` |
| 07 | Mettre en place le dépôt GitLab | `.gitlab-ci.yml` |
| 08 | Développer le service d’ingestion | `services/ingestion/` |
| 09 | Mettre en place Kafka | `docker-compose.yml + Kafka` |
| 10 | Définir le format des événements | `docs/data-contract/ais-position-v1.json` |
| 11 | Gérer la déduplication | `services/stream_processor/src/ais_processor/hot_store.py` |
| 12 | Stockage RAW / Bronze | `storage/` |
| 13 | Stockage Silver | `dbt/ais_analytics/models/staging/` |
| 14 | Partitionnement des données | `docs/architecture/storage.md` |
| 15 | Data Quality AIS | `dbt tests + scripts/check_freshness.py` |
| 16 | Modèle analytique navires | `dbt/ais_analytics/models/marts/dim_vessel.sql` |
| 17 | Modèles dbt staging | `dbt staging` |
| 18 | Marts trafic maritime | `dbt/ais_analytics/models/marts/fct_traffic_hourly.sql` |
| 19 | Pipeline temps réel Spark | `future Spark adapter / architecture` |
| 20 | API backend FastAPI | `services/api/` |
| 21 | WebSocket temps réel | `services/api/src/ais_api/ws_manager.py` |
| 22 | Frontend React TypeScript | `apps/web/` |
| 23 | Carte temps réel | `apps/web/src/components/Map.tsx` |
| 24 | Fiche navire | `apps/web/src/components/VesselPanel.tsx` |
| 25 | Historique des trajectoires | `GET /api/v1/vessels/{mmsi}/track` |
| 26 | Prédiction ETA | `future ML ETA service` |
| 27 | Détection d’anomalies | `future anomaly service` |
| 28 | Prévision du trafic | `future traffic forecast service` |
| 29 | Dashboard KPI | `apps/web KPI dashboard` |
| 30 | Tests automatisés | `tests/` |
| 31 | CI/CD GitLab | `.gitlab-ci.yml` |
| 32 | Dockerisation | `Dockerfiles + docker-compose.yml` |
| 33 | Monitoring | `Prometheus/Grafana + metrics` |
| 34 | Sécurité et secrets | `docs/security.md` |
| 35 | Documentation architecture | `docs/architecture + docs/adr` |
| 36 | Préparer démonstration finale | `docs/runbooks + scripts/smoke_test.py` |
