# Cahier des charges v2.0 — Étape 0 : audit de l'existant et plan de changement

- **Date** : 2026-12-03
- **Référence** : *Cahier des charges technique v2.0 — Détection multimodale du risque maritime*
  (AIS + météo + comportements atypiques + explicabilité + production), 3 décembre 2026.
- **Statut** : audit terminé, plan validé le 2026-12-03 (décisions §4).

Ce document décrit ce que le dépôt contient aujourd'hui, ce qui peut être réutilisé, les écarts avec
le cahier v2, les faits vérifiés sur la source AIS (étape 1, partielle) et le plan par étapes.

---

## 1. Audit de l'existant

### 1.1 Architecture actuelle (temps réel, Corne de l'Afrique)

```text
AISProvider (fixture | aisstream) → Kafka ais.positions.v1
    ├─ hot-state  → PostgreSQL/PostGIS (schéma serving)  → FastAPI (+ WebSocket Redis) → React/MapLibre
    └─ bronze-writer → Parquet zstd sur MinIO s3://ais/bronze (year/month/day/hour)
                                └─ DAG ais_bronze_cold_storage : compaction > 24 h (storage/cold_tier.py)
dbt (sur PostGIS, schéma serving) : silver → intermediate → detectors C01–C15 → marts
Airflow 3.3.2 : ais_transformations (dbt toutes les 5 min), ais_quality, ais_ml_features, full_refresh
Prometheus + Grafana : métriques API / pipeline
```

### 1.2 Composants réutilisables pour le cahier v2

| Composant | Où | Réutilisation prévue |
|---|---|---|
| Abstraction stockage local / S3 / HDFS | `storage/` | Écriture Bronze/Silver/Gold historiques sur MinIO, même layout Hive |
| MinIO + credentials compose | `docker-compose.yml` | Bucket(s) Bronze historique, snapshots référentiels, artefacts ML |
| Compaction Parquet zstd | `storage/cold_tier.py` | Modèle pour l'écriture Parquet partitionnée des archives AIS |
| Détecteurs dbt | `dbt/.../intermediate/detectors/` | C06 gaps AIS → **AIS Dark** ; C07 sauts → **spoofing** ; C08/C09 rencontres/transbordements → **STS candidats** ; C13 identité (clé IMO, noms/MMSI multiples, clone MMSI) → **identité** ; C12 déviations → **itinéraire** ; C14 tirant d'eau ; C15 escales |
| Macros épisodes / paires / géo | `dbt/.../macros/` | Réutilisées telles quelles sur le flux historique |
| Seeds référentiels | `seeds/mid_flags.csv`, `ports.csv`, `flags_of_convenience.csv` | MID → pavillon déclaré, ports |
| Seed `sanctioned_vessels.csv` | `seeds/` | **Vide (en-tête seul)** → à remplacer par des snapshots officiels versionnés |
| Score de risque | `marts/mart_risk_scores.sql` | À **refondre** (cf. écart E6) |
| Airflow + image | `airflow/`, `docker/airflow/Dockerfile` | DAGs d'ingestion historique, météo, entraînement, scoring |
| API FastAPI + onglet Analytique | `services/api`, `apps/web` | Endpoints et écrans KPI risque, revue humaine |
| CI GitLab | `.gitlab-ci.yml` | lint, tests, front, dbt parse, images ; à étendre (tests ML) |

### 1.3 Écarts avec le cahier v2

| # | Écart | Impact |
|---|---|---|
| E1 | **Aucune ingestion historique batch.** Seule l'ingestion temps réel (aisstream) existe. | Nouveau connecteur ZIP/CSV DMA, incrémental et reprenable |
| E2 | **dbt lit PostGIS** (`source serving.vessel_position_events`), pas le Parquet. ~2 To de CSV décompressés ne tiennent pas dans PostGIS sur un poste. | Moteur batch sur Parquet nécessaire (décision D2) |
| E3 | **Spark n'est pas déployé** : `services/spark_streaming/` est une référence non branchée (issue #19 ouverte). | Ne pas présumer d'un cluster Spark existant |
| E4 | **Aucune donnée météo / océan.** | Connecteurs + jointure spatio-temporelle |
| E5 | **Aucun référentiel sanctions réel**, aucune notion d'affiliation documentée, pas de snapshot daté. | Connecteurs listes officielles, matching IMO explicable, revue humaine |
| E6 | `mart_risk_scores` **multiplie** les signaux par `coef_profil` (pavillon de complaisance, etc.) et `coef_zone` dans un score unique. Le cahier §8.4 exige de garder séparés anomalie ML, règles métier et preuves documentaires, et de ne pas transformer un pavillon en anomalie. | Nouvelle sortie par navire à dimensions séparées ; l'ancien score reste pour l'existant jusqu'à validation |
| E7 | **Aucun ML réel** : `services/ml/` = règle de vitesse, ETA géodésique, moyenne mobile ; pas de scikit-learn, PyTorch, SHAP, ni MLflow. | Isolation Forest, LSTM/Transformer, fusion, SHAP, registre d'artefacts |
| E8 | **Pas de revue humaine ni de piste d'audit** des alertes. | Table d'alertes avec statut de revue, historique, justification |
| E9 | **Zone** : le dépôt cible la Corne de l'Afrique ; la source historique imposée (DMA) couvre les **eaux danoises** (Skagerrak, Kattegat, détroits danois, Baltique occidentale). | Décision D1 |

### 1.4 Points de vigilance relevés

- Le README de la DMA et le cahier annoncent une **virgule décimale** ; l'échantillon réel utilise un
  **point décimal** (cf. §2). Le parseur doit vérifier le format et non le supposer.
- `KPI_metier.md` §1.3 et §4.4 décrivent déjà la flotte fantôme et les KPI-E1 à E9 : base à
  réaligner sur les précautions du cahier v2 (pavillon ≠ affiliation ≠ sanction).

---

## 2. Étape 1 (partielle) — faits vérifiés sur la source AIS

Vérifiés le 2026-12-03 sur le bucket public derrière `http://aisdata.ais.dk/`
(`http://aisdata.ais.dk.s3.eu-central-1.amazonaws.com`, listing S3 `list-type=2`).

| Élément | Constat |
|---|---|
| Nommage | Un ZIP **par jour** : `aisdk-YYYY-MM-DD.zip`, contenant un seul `aisdk-YYYY-MM-DD.csv` (deflate) |
| Chemins | 2025-01-01 → 2025-02-26 sous le préfixe `2025/` ; à partir de 2025-02-27, à la racine du bucket |
| Couverture | **699 jours, 2025-01-01 → 2026-11-30, aucun jour manquant, aucun doublon** |
| Volume compressé | **455,3 Go** (480 Mo à 1,04 Go par jour, médiane 635 Mo) |
| Volume décompressé | ~3 à 4 Go par jour (2,99 Go le 2026-11-30, 4,09 Go le 2025-06-15) → **~2,3 To au total** (estimation) |
| Encodage | UTF-8 sans BOM, fins de ligne LF |
| Séparateur | virgule |
| Décimales | **point** (`57.121738`), contrairement au README |
| En-tête | Préfixé par `# ` : `# Timestamp,...` ; les colonnes de dimension s'appellent `A,B,C,D` (et non `Size A`…) |
| Horodatage | `dd/mm/yyyy HH:MM:SS` (fuseau à confirmer, UTC supposé à vérifier) |
| Valeurs sentinelles | `Unknown`, `Undefined`, `Unknown value`, champs vides |
| Types de mobile | `Class A`, `Class B`, `Base Station`, … (à filtrer) |
| Intégrité | ETag multipart + `ChecksumType FULL_OBJECT CRC64NVME` côté S3, utilisables dans le manifeste |

Format identique vérifié sur 2025-01-15, 2025-06-15 et 2026-11-30 (lecture des premiers Ko via
requêtes HTTP Range, sans téléchargement complet).

**Reste à vérifier à l'étape 1** : fuseau du timestamp, CGU/licence DMA, sources météo
(ERA5/CDS, Copernicus Marine, Open-Meteo : comptes, licences, résolution) et listes de sanctions
(UE, ONU, Royaume-Uni, États-Unis : formats, présence de l'IMO, conditions de réutilisation).
Aucune URL de ces sources n'est figée tant qu'elle n'a pas été vérifiée.

---

## 3. Plan de changement

Principe : **on ajoute une voie batch historique à côté du temps réel, sans dupliquer** les briques
existantes. Les détecteurs dbt restent la source des règles métier ; ils sont rendus exécutables
sur le Parquet historique.

### Étape 1 — Vérification des sources (fin)
- Fuseau horaire et CGU DMA ; météo (variables, résolution, licence, compte) ; listes de sanctions.
- Livrable : `docs/cdc-v2/01-sources.md` + ADR des sources retenues.

### Étape 2 — Prototype sur échantillon (1 à 7 jours AIS)
- `services/batch_ingestion/` (ou module dans `services/ingestion/`) : téléchargement d'un ZIP,
  manifeste (clé, taille, ETag, sha256, date de récupération), ZIP conservé tel quel en Bronze,
  conversion streamée CSV → Parquet partitionné par jour (jamais un DataFrame pandas global).
- Silver : typage, UTC, sentinelles → NULL, dédoublonnage, contrôles qualité (bornes, MMSI, vitesse).
- Météo sur la même fenêtre + jointure spatio-temporelle (écart temporel, distance, méthode, source,
  indicateur de manque ; météo ≤ t uniquement).
- Features cinématiques (distance géodésique, vitesse calculée, accélération, Δcap circulaire, gaps).
- Tests unitaires des cas limites (§5 du cahier).

### Étape 3 — Ingestion complète 2025–2026
- Idempotente (manifeste = état), reprenable, parallélisée par jour, DAG Airflow avec backfill.
- Monitoring : jours ingérés, lignes, rejets, durée.

### Étape 4 — Référentiels et événements
- Snapshots sanctions versionnés (autorité, URL, date de récupération, date d'effet, sha256).
- Matching IMO prioritaire, nom/MMSI en secondaire avec score de confiance ; cas ambigus → revue.
- Indicateurs AIS Dark / spoofing / STS / identité-pavillon à partir des détecteurs dbt existants.
- Sortie par navire à dimensions séparées (§8.4) : `anomaly_score`, `dark_activity_indicators`,
  `spoofing_indicators`, `sts_event_candidates`, `identity_change_indicators`,
  `sanctions_match_status`, `evidence_sources`, `confidence`, `review_status`.

### Étape 5 — Modèles
- Isolation Forest (baseline) : plusieurs réglages, seuil calibré sur validation, stabilité.
- Séquences par MMSI (masques, gaps) ; LSTM-AE vs encodeur Transformer.
- Fusion AIS + météo (concaténation, puis attention croisée si gain) ; comparaison AIS seul /
  AIS + météo sur le même test. Split temporel strict.

### Étape 6 — SHAP et KPI
- SHAP global/local (vérifier ce qu'explique `TreeExplainer` sur l'IF) ; règles et matches affichés
  à part.
- KPI §7 du cahier, filtrables, avec dénominateur, période et couverture ; « liés à la Russie » et
  « sanctionnés » jamais agrégés.
- Revue humaine : statut, historique, correction des faux rapprochements.

### Étape 7 — Production
- `ml/artifacts/` : joblib (sklearn), `state_dict` (PyTorch), config, schéma de features, metadata.
- Registre (MLflow si retenu), version d'artefacts **épinglée**, rollback, validation d'entrée,
  tests de chargement et de prédiction de référence.

---

## 4. Décisions validées (2026-12-03)

| # | Décision | Retenu |
|---|---|---|
| D1 | Zones | La plateforme temps réel couvre **toutes les zones** (ZEE mondiales, #38). Le **ML est entraîné sur les eaux danoises** (seule source historique disponible), mais il est **paramétré par zone et par source** : une nouvelle source historique (ex. Brest) s'ajoute par configuration, sans toucher au code des modèles. |
| D2 | Moteur batch | **Traitement en flux, jour par jour** (DuckDB / pyarrow), sans cluster ni chargement global en mémoire. Spark n'est pas déployé. |
| D3 | Conservation des données brutes | **Les ZIP et CSV ne sont pas conservés.** Chaque jour est téléchargé dans un répertoire temporaire, vérifié, transformé, puis supprimé. Seuls restent le manifeste et les jeux compacts nécessaires à l'entraînement. |
| D4 | Cadre d'usage | **Académique / non commercial** : les sources ouvertes non commerciales (ex. Open-Meteo, OpenSanctions) sont admissibles, sous réserve de vérifier leurs CGU à l'étape 1. |

### 4.1 Écart assumé avec le cahier (§4 « Conserver les archives ZIP originales individuellement »)

Le Bronze n'est pas un stockage brut immuable des ZIP. La traçabilité et la reproductibilité sont
assurées autrement :

- **manifeste par archive** : clé S3, URL, taille, ETag, CRC64NVME publié, sha256 calculé, date de
  récupération, nombre de lignes lues / rejetées, version du code d'ingestion ;
- la source DMA est publique et stable : une archive peut être **re-téléchargée** et vérifiée par
  son sha256 si un traitement doit être rejoué ;
- l'ingestion reste **incrémentale, idempotente et reprenable** : le manifeste sert d'état.

### 4.2 Paramétrage zone / source pour le ML

```yaml
# config/ml/zones/danish_waters.yaml (forme indicative)
zone_id: danish_waters
source: dma_aisdk            # connecteur historique (registre de sources)
bbox: [...]                   # ou référence à config/geo/
period: {start: 2025-01-01, end: 2026-11-30}
weather_source: ...           # choisi à l'étape 1
```

Les artefacts de modèle sont rangés et versionnés **par zone** (`ml/artifacts/<zone_id>/...`) :
un modèle entraîné sur les eaux danoises n'est jamais appliqué à une autre zone sans le signaler.

### 4.3 Volume à garder

À mesurer au prototype (étape 2) : taille d'un jour en Silver Parquet (colonnes utiles, navires
Class A/B, zstd) et en version rééchantillonnée (ex. une position par minute et par MMSI). Le
choix du jeu conservé pour l'entraînement se fera sur ces mesures.

## 5. Prochaine étape

Étape 1 terminée (cf. [01-sources.md](01-sources.md)) : fuseau, conditions DMA, météo/océan, sanctions →
`docs/cdc-v2/01-sources.md`.
