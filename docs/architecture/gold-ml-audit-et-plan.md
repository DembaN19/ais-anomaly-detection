# Gold ML — audit de l'existant et plan (cahier des charges v2.0)

Statut : **en cours de réalisation** — historique 2025-01-01 → 2026-11-30 traité (2026-12-13), reste
l'entraînement des modèles sur ces données ; l'avancement est suivi au §5 (mis à jour à chaque livraison).
Décisions validées le 2026-12-03 : [`docs/cdc-v2/00-audit-et-plan.md`](../cdc-v2/00-audit-et-plan.md) §4 ;
sources vérifiées : [`docs/cdc-v2/01-sources.md`](../cdc-v2/01-sources.md) ; exploitation :
[`docs/runbooks/gold-ml-dma.md`](../runbooks/gold-ml-dma.md).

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

## 3. Source AIS DMA — vérifiée (étape 1, 2026-12-03)

Détail et preuves : [`docs/cdc-v2/01-sources.md`](../cdc-v2/01-sources.md). En bref :

- bucket S3 public `aisdata.ais.dk` : un ZIP par jour `aisdk-YYYY-MM-DD.zip` ; du 2025-01-01 au
  2025-02-26 sous le préfixe `2025/`, ensuite à la racine (URL par défaut du pipeline) ;
- 699 jours 2025-01-01 → 2026-11-30 sans trou, 455 Go compressés, ~2,3 To de CSV ;
- CSV UTF-8, virgule, **point décimal**, en-tête `# Timestamp,…,A,B,C,D`, horodatage UTC (déduit du
  passage à l'heure d'été) ; ETag et `CRC64NVME` publiés par S3 (conservés dans le manifeste).

## 4. Architecture (validée, avec les écarts ci-dessous)

Principe : **un seul code de traitement par jour, deux modes de déclenchement**.

```text
DMA ZIP (jour J) -> Bronze : ZIP vérifié en temporaire + manifeste (sha256, ETag, CRC64NVME) — ZIP non conservé (D3)
                 -> Silver : Parquet jour (types, unités UTC, dédoublonnage, qualité, quarantaine)
                 -> Météo  : Open-Meteo ERA5 + Marine, serveur auto-hébergé (cache mensuel par cellule,
                             jointure Gold, sans futur)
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

## 5. Suivi d'avancement (mis à jour à chaque livraison)

Légende : ✅ fait et testé · 🟡 partiel · ⬜ à faire.

| Étape | Contenu | État | Livré / reste |
|---|---|---|---|
| 0 | Audit | ✅ | Ce document + `docs/cdc-v2/00-audit-et-plan.md` |
| 1 | Vérification des sources | ✅ | `docs/cdc-v2/01-sources.md` : DMA, Open-Meteo, UK / OFAC / OpenSanctions |
| 2 | Prototype 1 jour + météo | ✅ | Silver/Gold/événements ; URL vérifiées, ZIP non conservé, empreintes S3 ; météo ERA5 + Marine ; benchmark réel du 2025-03-01 (§5.1) |
| 3 | Backfill 2025–2026 + DAG quotidien | ✅ | DAGs `ais_dma_backfill` / `ais_dma_daily`, reprise par manifeste, ré-enrichissement météo des jours `partial` ; **backfill exécuté : 699 jours, 0 échec (§5.2)** |
| 4 | Référentiels et événements | ✅ | Coupures AIS, candidats STS (règle en couches, détecteur v3), identité ✅ ; snapshots UK / OFAC / OpenSanctions + rapprochement IMO / MMSI / nom + revue humaine ✅ (`referentials.py`, `sanctions.py`, DAG `ais_referentials`) ; STS filtrés ; sortie par navire à dimensions séparées `ml.vessel_risk_profile` ✅ |
| 5 | Modèles (Isolation Forest, LSTM, météo en contexte) | 🟡 | Premières versions entraînées sur l'historique réel (§5.3) : Isolation Forest `v2` (AIS seul) et LSTM `v2` (météo en contexte), alertes « expliquées par la météo » ; **reste : choisir et épingler les versions, `rescore`, activer le quotidien** |
| 6 | SHAP et KPI | ✅ | SHAP global et local ; `ml.kpi_daily` et `ml.kpi_sanctions` avec dénominateurs ; revue humaine (CLI) ; API `/api/v1/ml/*` et onglet « Gold ML » du front |
| 7 | Production (artefacts, registre, rollback) | ✅ | Artefacts immuables par zone, version épinglée, prédiction de référence au chargement, `rescore`, MLflow (suivi + Model Registry, service compose) |

### 5.1 Benchmark réel — 2025-03-01 (code `dma-2`, avant météo et features)

| Mesure | Valeur |
|---|---|
| ZIP | 629 Mo, téléchargé en 65 min (réseau du poste ~90 Ko/s via VPN, pas le code) |
| Lignes lues / doublons / quarantaine / Silver | 18 977 895 / 8 582 195 (45 %, réception multiple) / 453 336 / 10 395 700 |
| Gold (observations, navires Class A/B) | 9 822 447 lignes, 3 315 navires |
| Durées | Silver 71 s · Gold 18 s · événements 5 s · chargement Postgres 2 s |
| Mémoire maximale | 3,5 Go |
| Taille par jour | Silver 102 Mo · **Gold observations 389 Mo** · agrégats < 1 Mo |
| Événements | 2 147 coupures AIS · **16 352 candidats STS** · 5 481 événements d'identité |

Conclusions :
- le débit permet le backfill (≈ 2 min de calcul par jour hors téléchargement) ;
- **stockage** : 699 jours × (389 + 102) Mo ≈ **340 Go**, au-delà des ~290 Go libres → traité
  (décision du 2026-12-06) : seul le compact est gardé, le détail est purgé une fois le jour complet
  et rejoué depuis l'archive si besoin ;
- **STS** : trop de candidats (ports, mouillages) → traité : exclusion marquée (statut déclaré, zones
  portuaires déduites de l'AIS) ; 3 747 candidats non exclus sur 16 352.

### 5.2 Bilan du backfill — 2025-01-01 → 2026-11-30 (terminé le 2026-12-13)

Code `dma-3` sur les 699 jours, détecteur STS v3 partout.

| Mesure | Valeur |
|---|---|
| Jours | 699 / 699 traités, 0 en échec ou en attente ; 606 avec météo complète, 93 `partial` (janvier–juin 2025) |
| Archives DMA lues | 455 Go compressés, non conservées (D3) |
| Lignes lues / doublons / quarantaine | 13,44 G / 5,74 G (43 %) / 306 M |
| Silver / Gold (observations) | 7,71 G / 7,32 G lignes |
| Heures-navire (features ML) | 51,6 M |
| Navires-jours (Postgres) / navires distincts | 3,47 M / 68 297 |
| Événements (Postgres) | 3,23 M coupures AIS · 6,42 M événements d'identité · 437 171 candidats STS dont **79 523 non exclus** (74 693 STS, 4 830 soutages) |
| Stockage MinIO | Gold ML 11,1 Go · Silver 0,8 Go · cache météo 0,3 Go (détail purgé, §5.1) |

Météo des 93 jours `partial`, mesurée sur les heures-navire (position moyenne, filtre de la zone
`danish_waters` de l'entraînement) :

| | Observations | Sans météo | Heures-navire touchées |
|---|---|---|---|
| Dans la zone | 951,9 M | 60 406 (0,006 %) | 4 014 / 6,26 M (0,06 %) |
| Hors zone | 6,8 M | 907 610 (13,3 %) | 23 583 / 117 413 (20 %) |

Les manques sont presque tous hors de la zone (cellules terrestres ou lointaines demandées avant la
bbox météo) : négligeables pour l'entraînement, qui garde `weather_missing_rate` comme feature. Ils
peuvent être comblés sans quota par `cli refresh-weather` via le serveur local si besoin.

Déroulé : quota Open-Meteo public épuisé dès juillet 2025 (≈ 1 mois traité par jour) → bbox météo
et échec bloquant sur quota (!36), puis serveur Open-Meteo auto-hébergé synchronisé depuis le bucket
open-data, valeurs identiques à 100 % à l'API publique (!37) : ~2 à 5 min par jour ensuite. Les jours
de janvier à juin ont été rejoués pour la règle STS v3 avec leur météo en cache (aucun appel).

### 5.3 Premiers entraînements — zone `danish_waters` (2026-12-13)

Entraînement 2025, validation janvier–mai 2026, test juin–novembre 2026 ; 5 000 heures-navire par
jour au plus (1,83 M / 0,76 M / 0,92 M lignes) ; aucune vérité terrain, donc aucune précision.

**Décision** : la météo est un contexte du comportement, jamais une anomalie en soi (un changement
de cap par gros temps peut être un évitement légitime). La `v1` de l'Isolation Forest, avec la
météo en entrée, isolait les tempêtes : pression, vagues, rafales, vent et houle en tête du SHAP
global. D'où la `v2` (runbook, « Modèles »).

| | Isolation Forest `v1` (météo en entrée) | Isolation Forest `v2` (AIS seul) |
|---|---|---|
| Réglage retenu | 300 arbres, 512 lignes, 70 % des variables | idem |
| Stabilité (Spearman entre 2 graines, validation) | 0,994 | 0,995 |
| Alertes en test (seuil = 99e centile de validation) | 0,88 % | 0,98 % |
| Variables les plus influentes (SHAP global) | pression, vagues, rafales, vent, houle | écart cap/route, taux de changement de cap, changement de cap max, vitesse max, nombre de messages |

Gros temps (95e centile 2025 de la zone) : vent moyen 10,4 m/s, rafales 15,7 m/s, vagues 1,68 m,
houle 0,96 m. Sur un jour par semaine de la période de test (2,2 M heures-navire) : 9,4 % des
heures par gros temps, 0,94 % en alerte, dont **3,4 % expliquées par une manœuvre par gros temps**.

LSTM `v2` (fenêtres de 24 h, 5 passes, 182 500 / 75 500 / 91 500 fenêtres) :

| | AIS + météo en contexte | AIS seul |
|---|---|---|
| Erreur de reconstruction de l'AIS, validation / test | 1,27 / 1,48 | 1,17 / 1,31 |
| Alertes en test | 1,15 % | 0,99 % |

- Le contexte météo **n'améliore pas** encore la reconstruction (−8 %, `weather_context_error_reduction`)
  et les deux modèles alertent sur des fenêtres différentes (Jaccard 0,27). Avec 5 passes et une
  taille cachée de 32, six entrées de plus semblent surtout à apprendre : à revoir (plus de passes,
  taille cachée) avant d'épingler un modèle de séquences.
- Le test (été–automne 2026) a une erreur plus haute que la validation (hiver–printemps) dans les
  deux cas : saisonnalité à surveiller.
- Mémoire : 4 Go de pointe pour l'Isolation Forest et 2,8 Go pour les séquences, après
  correctifs (MR !39 : chargement jour par jour, 5 000 lignes/jour, MLflow allégé). La préparation
  des fenêtres prend ~1 h 30 (toutes les fenêtres du jour construites puis 500 tirées) :
  tirer les fins de fenêtre d'abord la ramènerait à quelques minutes.

### Journal

| Date | Étape | Livraison |
|---|---|---|
| 2026-12-13 | 5 | Premiers entraînements réels : Isolation Forest `v1` (météo en entrée, isole les tempêtes) puis `v2` (AIS seul), LSTM `v2` (météo en contexte), alertes expliquées par la météo (§5.3, !39) |
| 2026-12-13 | 4 | Sanctions : snapshots UK / OFAC / OpenSanctions du jour, 20 215 correspondances à revoir, 14 989 profils de risque ; DAG `ais_referentials` réactivé (07:00) |
| 2026-12-13 | 3 | Backfill terminé : 699 jours, 0 échec, STS v3 rejoué sur janvier–juin 2025, stack complète redémarrée (MLflow compris) (§5.2) |
| 2026-12-11 | 3 | Météo par un serveur Open-Meteo auto-hébergé (`open-meteo`, `open-meteo-sync`, `DMA_WEATHER_API_URL`), sans quota, valeurs identiques à l'API publique (!37) |
| 2026-12-11 | 3 | Météo demandée dans la bbox de la zone ML seule (grille 0,25°), quota épuisé = échec du jour au lieu d'un `partial` définitif, mode cache seul (!36) |
| 2026-12-11 | 4 | Règle STS en couches (détecteur v3) pour réduire les faux positifs (!35) |
| 2026-12-03 | 0–1 | Audit, décisions D1–D4, vérification des sources |
| 2026-12-06 | 2–4 | Pipeline DMA (Bronze → Silver → Gold → Postgres), DAGs backfill / quotidien, événements |
| 2026-12-06 | 2 | URL vérifiées par défaut (préfixe `2025/` avant le 2025-02-27), ZIP non conservé (D3, `DMA_KEEP_ARCHIVES` pour l'inverse), ETag/CRC64NVME au manifeste, migration automatique des colonnes du manifeste, couche `weather` (Open-Meteo ERA5 + Marine) |
| 2026-12-06 | 7 | Pile Docker complète démarrée et vérifiée : Airflow (DAGs DMA / ML / référentiels sans erreur d'import, torch 2.15 CPU, MLflow 3.18, `verify-source` OK), API, front, MLflow joignable depuis Airflow, MinIO |
| 2026-12-06 | 7 | Builds Docker robustes aux réseaux lents (cache pip/npm, délais, nouvelles tentatives), image MLflow construite depuis PyPI (ghcr.io injoignable derrière le VPN), procédure « Lancer le Gold ML complet » au runbook, zone rapide `danish_waters_q1_2025` ; images api / ingestion / hot-state / bronze-writer / web construites, Airflow et MLflow en cours au moment du push |
| 2026-12-06 | 6 | API `/api/v1/ml` (statut, KPI, navires par dimension, preuves d'un navire) et onglet « Gold ML » ; plafond de fenêtres de séquences par jour (mémoire) |
| 2026-12-06 | 4–6 | `ml.vessel_risk_profile` (dimensions séparées), `ml.kpi_daily`, `ml.kpi_sanctions`, `cli risk-profile`, tâches `risk_profile` des DAGs |
| 2026-12-06 | 3 | Purge du détail (Silver, Gold observation, météo jointe) des jours complets, rejeu automatique depuis l'archive si une couche de détail doit être refaite |
| 2026-12-06 | 4 | Candidats STS : exclusion marquée (déclarés à quai / au mouillage, zones portuaires déduites des navires amarrés), détecteur v2 ; colonnes ajoutées automatiquement aux tables Postgres |
| 2026-12-06 | 2 | Benchmark réel d'une journée : débit OK, stockage et STS à traiter (§5.1) |
| 2026-12-06 | 5–7 | Extra `ml` (scikit-learn, shap, torch CPU, mlflow-skinny), couches `features` / `score`, Isolation Forest + SHAP, séquences LSTM / attention, registre d'artefacts + MLflow, DAG `ais_ml_training` |
| 2026-12-06 | 4 | Snapshots de sanctions (UK 693 navires, OFAC 1 570, OpenSanctions : désignations UE/ONU/CA/CH séparées des signalements tiers et des détentions), rapprochement explicable, revue humaine en ajout seul, DAG `ais_referentials` |

## 6. Risques et limites identifiés

- Volume : 2,3 To ne tient pas dans PostgreSQL ; le Gold observation (389 Mo/jour mesurés) dépasse le
  disque disponible sur 699 jours (§5.1).
- Latence ERA5 : la météo la plus récente peut manquer ; d'où le re-enrichissement des derniers jours.
- Quota Open-Meteo gratuit (10 000 appels/jour, chaque point compte) : levé par le serveur
  auto-hébergé ; il dépend de la synchro du bucket open-data (ERA5 publié avec ~5 jours de retard,
  `open-meteo-sync` toutes les 6 h). Revenir à l'API publique (`DMA_WEATHER_API_URL=`) réexpose au quota.
- Couverture : une coupure AIS près des côtes danoises peut refléter la couverture des récepteurs, pas un
  comportement ; les indicateurs `dark` doivent porter ce contexte.
- Sanctions : rapprochement sur le dernier snapshot seulement (pas de statut historique) ; l'OFAC ne
  date pas ses désignations ; les noms seuls donnent beaucoup de faux positifs (revue obligatoire).
- Labels : aucune vérité terrain n'existe dans le dépôt ; aucune accuracy ne sera publiée sans labels fiables.
- Dépendances ML lourdes dans l'image Airflow (torch CPU ~200 Mo) ; image et service MLflow non
  testés en Docker à ce stade.

## 7. Décisions (validées le 2026-12-03, détail dans `docs/cdc-v2/00-audit-et-plan.md` §4)

1. Géographie : second jeu de données DMA (eaux danoises) pour le ML, paramétré par zone et source ;
   le temps réel couvre toutes les zones.
2. Stockage : les ZIP/CSV ne sont **pas** conservés (D3) ; manifeste + Parquet Silver/Gold sur MinIO.
3. Moteur : pyarrow jour par jour, sans Spark.
4. Gold ML : Parquet sur MinIO + agrégats Postgres (schéma `ml`).
