# Gold ML — audit de l'existant et plan (cahier des charges v2.0)

Statut : **étape 0 (audit) et début de l'étape 1 (vérification des sources)**. Aucun code applicatif
n'est modifié par ce document. Il doit être validé avant l'étape 2 (prototype).

Objectif demandé : le pipeline traite **d'abord tout l'historique AIS (2025–2026)**, puis **tourne chaque
jour** pour enrichir la table **Gold ML**.

## 1. Audit de l'existant (état de `main`)

| Brique | Constat | Réutilisation |
|---|---|---|
| Orchestration | Airflow 3.3.2, `LocalExecutor`, 5 DAGs (`ais_transformations` */5 min, `ais_ml_features` horaire, `ais_quality`, `ais_bronze_cold_storage` quotidien, `ais_full_refresh` manuel) | Oui : mêmes conventions (BashOperator, `max_active_runs=1`, `catchup=False`) |
| Stockage objet | MinIO (`s3://ais/bronze`), adaptateurs `storage/` (local, S3/MinIO, HDFS), Parquet Hive `year/month/day/hour`, `cold_tier.py` idempotent | Oui : même client S3 (`storage.s3_parquet`) et même logique d'écriture atomique |
| Schéma Bronze | `AIS_POSITION_SCHEMA` (18 colonnes) construit sur `AISPosition` (contrat `ais.positions.v1`) | **Insuffisant** pour le CSV DMA (voir §3) : ne pas modifier v1, créer un schéma dédié |
| Hot store | PostgreSQL/PostGIS, `serving.vessel_position_events` | Non pour l'historique (volume) ; oui pour des agrégats compacts |
| dbt | Silver (`silver_ais_positions`), détecteurs C01–C15 (gaps, sauts de position, rencontres, transbordements, identité…), marts dont `mart_risk_scores`, seed `sanctioned_vessels.csv` | Les **règles** sont à réutiliser comme référence ; les modèles lisent uniquement `serving.vessel_position_events` (`sources.yml`), pas les Parquet |
| Sanctions | `seeds/sanctioned_vessels.csv` : **en-tête seul, aucune ligne** | À remplacer par des snapshots officiels versionnés (cahier §3.3) |
| ML | `services/ml/src/ais_ml/` : règle de saut de vitesse, ETA baseline, moyenne mobile (échafaudage) ; `scripts/build_features.py` : table `features.vessel_recent_features` recréée toutes les heures sur 15 min | Aucun modèle, scaler, artefact ni registre ; pas de table Gold |
| Dépendances | `pyproject.toml` : pyarrow, sqlalchemy, httpx… ; **ni pandas/polars/duckdb, ni scikit-learn, torch, shap, mlflow** ; image Airflow : dbt + pyarrow seulement | À ajouter via `uv add` (+ `uv.lock`) et à l'image Airflow |
| Spark | `services/spark_streaming` existe mais **n'est pas dans `docker-compose.yml`** (« référence, optionnel », issue #19) | Décision à prendre (voir §4) |
| CI / qualité | ruff, pytest (85 tests), build web, `dbt parse`, images Docker | Toute nouvelle brique doit passer ces jobs |
| Observabilité | Prometheus + Grafana, `libs/ais_common/observability.py` | À réutiliser pour débit, retard du backfill, taux de données manquantes |

## 2. Point d'attention : la géographie

La plateforme actuelle cible la **Corne de l'Afrique** (`config/geo`, zones ZEE mondiales filtrables).
La source du cahier des charges (`aisdata.ais.dk`, Danish Maritime Authority) couvre les **eaux danoises**
(Baltique / détroits danois). Les deux périmètres ne se recouvrent pas. Le filtre de zone par ZEE (#38)
permet de les faire coexister, mais le Gold ML DMA doit porter une colonne `source` et ses propres zones.
À confirmer : le Gold ML est-il un second jeu de données à côté du temps réel, ou le remplace-t-il ?

## 3. Source AIS DMA — ce qui est vérifié et ce qui ne l'est pas

Vérifié par recherche (sources secondaires, pas encore par téléchargement réel) :

- archives ZIP contenant un CSV par jour (mensuelles jusqu'en 2024-02, quotidiennes ensuite) ;
- plusieurs dialectes de CSV ont existé (22 ou 26 colonnes ; séparateur virgule ou point-virgule ; virgule décimale
  pour certaines périodes) → le parseur doit détecter le dialecte **par fichier** ;
- le CSV contient des colonnes absentes de `AIS_POSITION_SCHEMA` : Type of mobile, ROT, Callsign, Ship type,
  Cargo type, Width, Length, Type of position fixing device, Data source type, Size A–D ;
- valeurs sentinelles à traiter (lat 91, lon 181, heading 511, IMO « Unknown »).

**Non vérifié** : la page d'index `http://aisdata.ais.dk/` ne renvoie pas de listing exploitable depuis mon
environnement, et je n'ai pas pu télécharger un ZIP réel. Le nommage exact, les URL, l'encodage, la taille
réelle de 2025–2026 (le cahier annonce 2,3 To) sont donc à valider (étape 1) depuis une machine ayant accès
au réseau, avec `curl -I` sur un ZIP et un échantillon d'une journée.

## 4. Architecture proposée (à valider)

Principe : **un seul code de traitement par jour, deux modes de déclenchement**.

```text
DMA ZIP (jour J) -> Bronze : ZIP original + manifeste (checksum, taille, date, statut)
                 -> Silver : Parquet jour (types, unités UTC, dédoublonnage, qualité, quarantaine)
                 -> Météo  : ERA5 / Copernicus Marine (snapshot Bronze, jointure Silver -> Gold)
                 -> Gold ML: Parquet partitionné par jour (features, indicateurs, scores, provenance)
                 -> Postgres : agrégats compacts par navire/jour pour l'API, dbt et le tableau de bord
```

Choix structurants proposés :

1. **Traitement par jour** (une partition = une unité de reprise), sans jamais charger plusieurs jours dans
   un DataFrame. Moteur à trancher après le benchmark d'une journée complète (cahier §10 de l'annexe) :
   DuckDB ou Polars dans un worker Airflow d'abord ; Spark seulement si le débit mesuré l'exige
   (il n'est pas déployé aujourd'hui).
2. **Idempotence par partition** : chaque couche écrit `date=YYYY-MM-DD` en remplaçant la partition ;
   rejouer un jour ne crée jamais de doublon (même principe que `cold_tier.archive_partition`).
3. **Manifeste d'ingestion** (table Postgres `ml.ingestion_manifest` ou fichier Parquet) :
   `jour, url, checksum, taille, statut par couche (bronze/silver/météo/gold), tentative, erreur, version du code`.
   Il pilote la reprise et le passage de relais.
4. **Deux DAGs, mêmes tâches** :
   - `ais_dma_backfill` : `schedule=None`, déclenché à la main, une tâche mappée par jour de 2025-01-01 à la
     veille, concurrence limitée par un pool Airflow, reprise automatique des jours non terminés ;
   - `ais_dma_daily` : quotidien, traite J-1 (avec contrôle de disponibilité de l'archive), puis re-enrichit
     les N derniers jours dont la météo était manquante.
5. **Passage de relais** : le DAG quotidien ne démarre qu'à partir du dernier jour contigu marqué `gold=ok`
   dans le manifeste ; un trou bloque l'exécution et alerte, au lieu de produire un Gold incomplet.
6. **Sans fuite du futur** : la météo jointe à `t` ne vient que de pas de temps ≤ `t`, avec écart temporel,
   distance de cellule, méthode et indicateur de météo manquante conservés (cahier §5).
7. **Entraînement séparé de l'inférence** : le DAG quotidien applique une **version figée** des artefacts
   (modèle, scaler, ordre des features, seuil, schéma) ; le réentraînement est un job distinct, versionné.
8. **Séparation des dimensions** dans Gold : score d'anomalie ML, indicateurs comportementaux (dark, spoofing,
   STS candidats, changements d'identité), correspondance documentaire (liste, autorité, date) et statut de revue
   restent des colonnes distinctes. Aucune colonne ne qualifie un navire d'illicite ; le pavillon n'entre jamais
   seul dans un score.

## 5. Plan par étapes (rappel cahier §14) et état

| Étape | Contenu | État |
|---|---|---|
| 0 | Audit | **Fait (ce document)** |
| 1 | Vérification des sources : listing DMA, ZIP/CSV réels, ERA5 / Copernicus Marine / Open-Meteo, référentiels officiels de sanctions | **Partielle** : à finir avec accès réseau |
| 2 | Prototype sur 1 journée complète : benchmark débit, décompression, parsing, jointure météo, taille des features | À faire après validation |
| 3 | Backfill 2025–2026 + DAG quotidien | À faire |
| 4 | Référentiels et événements (identité, sanctions, dark AIS, spoofing, STS) | À faire |
| 5 | Modèles : Isolation Forest, LSTM/Attention, fusion météo | À faire |
| 6 | SHAP et KPI | À faire |
| 7 | Production : artefacts, registre, rollback, documentation | À faire |

## 6. Risques et limites identifiés

- Volume : 2,3 To ne tient pas dans PostgreSQL ; la capacité disque du MinIO cible est à confirmer.
- Latence ERA5 : la météo la plus récente peut manquer ; d'où le re-enrichissement des derniers jours.
- Couverture : une coupure AIS près des côtes danoises peut refléter la couverture des récepteurs, pas un
  comportement ; les indicateurs `dark` doivent porter ce contexte.
- Sanctions : le seed actuel est vide ; aucun rapprochement ne peut être produit tant que des snapshots
  officiels (autorité, date d'effet, empreinte) ne sont pas importés.
- Labels : aucune vérité terrain n'existe dans le dépôt ; aucune accuracy ne sera publiée sans labels fiables.
- Dépendances ML lourdes à ajouter à l'image Airflow (taille, version Python 3.11).

## 7. Décisions à valider avant l'étape 2

1. Géographie : second jeu de données DMA (eaux danoises) à côté du temps réel Corne de l'Afrique, ou périmètre unique ?
2. Stockage cible de l'historique : capacité et emplacement (MinIO local, serveur UTT, S3).
3. Moteur de traitement : DuckDB/Polars par jour (proposé) ou Spark.
4. Emplacement du Gold ML : Parquet sur MinIO (proposé) + agrégats Postgres.
