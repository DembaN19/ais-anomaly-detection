# Couverture des KPI métier par les marts dbt

- **Référence** : [`KPI_metier.md`](../../KPI_metier.md) (S01–S07, C01–C15, KPI P / D / E, scores)
- **Modèles** : `dbt/ais_analytics/models/`, schéma PostgreSQL `analytics`
- **Issues** : #18 (marts trafic), #27 (détection d'anomalies)
- **Date** : 2026-10-25

## 1. État initial (avant cette branche)

Les marts couvraient partiellement 4 KPI de situation sur 7. **Aucun KPI d'anomalie** n'était calculé.

| KPI | État | Existant | Manque |
|---|---|---|---|
| S01 Navires actifs | 🟡 | `mart_dashboard_kpis.active_vessels` (15 min), `fct_traffic_hourly` | filtrage MMSI, par type / pavillon, en mouvement / à l'arrêt, fenêtres 30 min / 24 h |
| S02 Vitesse moyenne | 🟡 | moyenne brute des SOG | navires en mouvement seulement, moyenne par navire puis entre navires, médiane, P95, par type |
| S03 Navires par zone | 🟡 | `fct_zone_traffic` | temps de présence cumulé, maillage |
| S04 Destinations | 🔴 | `dim_vessel.destination` brute | normalisation UN/LOCODE, taux vides / non reconnues |
| S05 ETA | 🔴 | `dim_vessel.eta` brute | ETA calculée, écart, taux expirées / manquantes |
| S06 Trafic par port | 🔴 | — | ports, escales (C15), arrivées / départs, durée |
| S07 Qualité du flux | 🟡 | latence, fraîcheur | messages / min, navires sans statique |
| C01–C15 | 🔴 | `/api/v1/anomalies` hors dbt (ΔSOG ≥ 15 nd / 30 min, ≠ C05) | tous les détecteurs |
| KPI P1–P7, D1–D8, E1–E9 | 🔴 | — | tout |
| Scores P7 / D8 / E9 | 🔴 | — | tout |

Défaut relevé : `mart_dashboard_kpis.vessels_with_positions` répétait exactement la formule
de `active_vessels`.

## 2. Blocages identifiés

1. **Données absentes du pipeline** : statut de navigation (C10, C15) et tirant d'eau (C14, E7)
   ne sont pas conservés par l'ingestion. Le type, la destination et l'ETA sont seulement dans le
   JSON `payload` de `serving.vessel_position_events`.
2. **Données de référence absentes** : pavillons (table MID), ports de la zone, pavillons de
   complaisance, navires sanctionnés, autorisations de pêche, trait de côte, ZEE, carte de
   couverture AIS.
3. **Périmètre** : `KPI_metier.md` cible la ZEE et les ports **français**, alors que la plateforme
   couvre la **Corne de l'Afrique**. Les zones « ZEE / réglementée / rebond / à risque » sont à
   décider avec le métier.
4. **Couverture aisstream faible** (cf. [ADR-0005](../adr/0005-source-ais.md)) : les gaps AIS
   (C06) mesurent surtout des trous de réception.

## 3. Plan

1. Conserver `navigational_status` et `draught_m` dans `AISPosition` (ajout optionnel, compatible).
2. dbt : prétraitement commun (§3.1) dans silver, seeds de référence, variables pour les seuils
   et les zones métier.
3. Un modèle par critère C01–C15, une table d'événements unifiée, les KPI P / D / E et les scores.
4. Compléter les KPI de situation S01–S07.
5. Documenter ce qui reste bloqué et ce qui dépend d'une décision métier.

## 4. État après implémentation

Légende : ✅ calculé · 🟡 calculé avec une approximation ou un référentiel à compléter ·
⚙️ calculé mais vide tant qu'un paramètre métier n'est pas renseigné · ⛔ non calculable en l'état.

### 4.1 KPI de situation

| KPI | État | Table (schéma `analytics`) | Remarque |
|---|---|---|---|
| S01 Navires actifs | ✅ | `mart_active_vessels` | fenêtres 30 min / 24 h, par type, pavillon (MID), en mouvement / à l'arrêt |
| S02 Vitesse moyenne | ✅ | `mart_speed_stats` | navires en mouvement, moyenne par navire puis entre navires, médiane, P95, par zone et type |
| S03 Navires par zone | 🟡 | `fct_zone_traffic`, `mart_density_grid` | temps de présence cumulé ; maille régulière de 0,1° au lieu de H3 ; seulement 4 zones (pas de ZEE / 12 NM / AMP) |
| S04 Destinations | 🟡 | `mart_destinations` | UN/LOCODE via 26 ports et leurs alias ; taux vides / non reconnues |
| S05 ETA | ✅ | `mart_eta` | ETA calculée (distance restante / vitesse récente), écart, statut manquante / expirée / valide |
| S06 Trafic par port | 🟡 | `fct_port_calls`, `mart_port_traffic_daily` | escales (C15) par rayon autour du port, pas de polygones ; à quai / mouillage selon le statut déclaré |
| S07 Qualité du flux | 🟡 | `mart_feed_quality` | messages / min, part écartée au prétraitement, navires sans statique, latence. Les rejets DLQ restent dans Prometheus |
| Synthèse | ✅ | `mart_dashboard_kpis` | une ligne, même sans données |

### 4.2 Critères communs

Table unifiée : `fct_anomaly_events` (une ligne par événement, avec `details` lisible).

| Critère | État | Remarque |
|---|---|---|
| C01 Immobilisation | ✅ | hors port (rayon) et hors mouillage déclaré |
| C02 Dérive | ✅ | « moteur non utilisé » non observable |
| C03 Loitering | 🟡 | distance à la côte approchée par la distance au port le plus proche |
| C04 Changement de cap | ✅ | |
| C05 Changement de vitesse | ✅ | |
| C06 Gap AIS | 🟡 | seuil terrestre 6 h ; pas de carte de couverture |
| C07 Position incohérente | 🟡 | vitesse apparente ; « position à terre » demande un trait de côte |
| C08 Rencontre en mer | ✅ | fenêtres de 10 min |
| C09 Transbordement | ✅ | |
| C10 Pêche apparente | 🟡 | variation moyenne du COG comme mesure des virages, à calibrer |
| C11 Approche côtière | ⛔ | trait de côte nécessaire |
| C12 Écart de route | 🟡 | cap vs direction de la destination ; pas de routes de référence |
| C13 Identité | 🟡 | IMO invalide, noms / MMSI multiples par IMO, MMSI cloné ; MID vs pavillon non testable |
| C14 Tirant d'eau | ✅ | nécessite le tirant d'eau ingéré (ajouté sur cette branche) |
| C15 Escale | ✅ | |

### 4.3 KPI d'activité et scores

Tables : `fct_kpi_events` (événements), `dim_vessel` (profil E8), `mart_risk_scores` (P7, D8, E9).

| KPI | État | Dépend de |
|---|---|---|
| P1, P2, P3, P6 | ⚙️ | `eez_zone_ids`, `fishing_regulated_zone_ids` ; P3 aussi de `seeds/fishing_authorizations.csv` |
| P4 | ⚙️ | idem (somme de P2 / P3) |
| P5 | ✅ | |
| D1, D2, D5, D6 | ✅ | |
| D3 | ⚙️ | `rebound_zone_ids` |
| D4 | ⛔ | trait de côte (C11) |
| D7 | ⚙️ | `risk_zone_ids`, colonne `is_risk` de `seeds/ports.csv` |
| E1, E3, E4, E6, E7 | ✅ | |
| E2 | ⚙️ | `seeds/sanctioned_vessels.csv` |
| E5 | ⚙️ | colonne `is_sanctioned` de `seeds/ports.csv` |
| E8 | 🟡 | sanctions + pavillon de complaisance + identité ; âge du navire absent de l'AIS |
| P7, D8, E9 | ✅ | poids `risk_weights`, `coef_zone` via `sensitive_zone_ids`, seuils orange / rouge |

## 5. Validation

Trajectoires synthétiques avec anomalies injectées (méthode §5.1) sur PostgreSQL 16 :
chaque critère et chaque KPI se déclenche sur le scénario prévu, et seulement là. Les KPI
⚙️ ont été vérifiés en renseignant des zones, un navire sanctionné et un port à risque de
test. `dbt build` : 97 / 97 (modèles, seeds, tests de schéma, tests unitaires), base vide
comprise.

Non vérifié : volumes réels et exécution sur Snowflake (macros et `cluster_by` prévus, non
exécutés).

## 5 bis. Matérialisation incrémentale

Les faits, événements et agrégats temporels sont incrémentaux ; les dimensions et tables
d'état courant restent reconstruites en entier à chaque run (petites, et elles suivent
immédiatement les seeds).

| Modèle | Matérialisation | Clé / fenêtre |
|---|---|---|
| `silver_ais_positions`, `fct_vessel_position`, `int_declared_destinations` | incrémental `append` + anti-jointure | filigrane `ingested_at` (marge `ingestion_lookback_minutes`) ou `processed_at` |
| `int_position_segments` | incrémental `delete+insert` | `event_id` ; par navire, depuis sa plus ancienne nouvelle position, avec la position précédente en contexte (exact avec des données en retard) |
| `int_vessel_identity`, `int_vessel_latest` | incrémental `delete+insert` | (MMSI, IMO, nom) / MMSI, fusion avec l'état stocké |
| Détecteurs C01–C10, C12, C14, C15, co-localisation, `int_destination_changes` | incrémental `delete+insert` + `incremental_predicates` | par navire (ou paire) ; seules les lignes finissant dans la fenêtre glissante sont remplacées |
| `int_vessel_buckets`, `int_vessel_pairs`, `int_vessel_hourly`, `fct_traffic_hourly`, `fct_zone_traffic`, `mart_speed_stats`, `mart_feed_quality` | incrémental `delete+insert` | heures (ou fenêtres de 10 min) de la fenêtre glissante |
| `mart_density_grid` | incrémental `delete+insert` | jours de la fenêtre glissante |
| `fct_anomaly_events` | vue | union des détecteurs |
| `dim_vessel`, `int_destinations`, `c13_identity_issues`, `fct_kpi_events`, `fct_port_calls`, `mart_*` d'état courant, `mart_risk_scores`, `mart_dashboard_kpis` | table (reconstruction complète) | — |

**Fenêtre glissante** : `incremental_reprocess_hours` (48 h par défaut), bornée sur l'heure
(ou le jour) et figée à la compilation depuis `run_started_at`, si bien que le `SELECT` et le
`DELETE` utilisent la même borne. Un épisode encore ouvert à la borne est recalculé depuis son
début ; un épisode pas encore qualifié est rattrapé par une marge de « durée minimale + écart ».

**Pruning** : `cluster_by` (`to_date(...)`, MMSI) pour Snowflake ; index B-tree sur les clés et
BRIN sur les colonnes temporelles pour PostgreSQL (`cluster_by` n'existe pas sur
dbt-postgres).

**Vérification** : sur les scénarios synthétiques, une construction en deux lots (borne de
fenêtre au milieu des épisodes, 5 configurations de fenêtre et de découpage) puis un run sans
nouvelle donnée donnent un résultat identique, table par table, à une reconstruction
complète. Le test a révélé et fait corriger trois cas : épisodes non qualifiés coupés à la
borne, saut consécutif (E4) perdu à la borne, borne journalière dépendante du fuseau de la
session.

**Couches et tags** : chaque dossier dbt porte un tag (`reference` pour les seeds, `silver`,
`intermediate`, `detectors`, `marts`). Le DAG `ais_transformations` construit les couches dans cet
ordre (`dbt run --select tag:<couche>`), et lance les tests de chaque couche en parallèle de la
suivante.

**Changement de structure** : `on_schema_change: append_new_columns`. Une table incrémentale
construite par une version antérieure d'un modèle reçoit les nouvelles colonnes (NULL sur les
lignes existantes) au lieu de faire échouer le run ; `ais_full_refresh` les remplit.

**Règles d'exploitation** :

- après une panne de la chaîne plus longue que la fenêtre, ou l'arrivée de données plus
  anciennes que la fenêtre : `dbt build --full-refresh` ;
- après une mise à jour qui modifie la structure d'un modèle incrémental (nouvelles
  colonnes) : DAG `ais_full_refresh`, pour remplir les colonnes des lignes existantes ;
- après une modification des seuils (variables `c..`) : `dbt build --full-refresh`, sinon
  seule la fenêtre récente utilise les nouveaux seuils ;
- après une modification de `sanctioned_vessels`, `fishing_authorizations`,
  `flags_of_convenience` ou des colonnes `is_risk` / `is_sanctioned` des ports : rien à faire,
  les tables qui en dépendent sont reconstruites à chaque run ;
- après une modification des coordonnées / rayons de `ports` ou de `port_aliases` :
  `dbt build --full-refresh`, car le port le plus proche et la destination de chaque position
  sont stockés dans `int_position_segments`.

## 6. Décisions à prendre avec le métier

1. **Périmètre** : ZEE française (comme écrit dans `KPI_metier.md`) ou zones de la Corne de
   l'Afrique. Selon la réponse, ajouter les polygones dans `config/geo/zones.geojson` et
   renseigner `eez_zone_ids`, `fishing_regulated_zone_ids`, `rebound_zone_ids`,
   `risk_zone_ids`, `sensitive_zone_ids` dans `dbt_project.yml`.
2. **Référentiels** : navires sanctionnés (UE / OFAC), autorisations de pêche, ports à risque
   ou sous sanctions, vérification des coordonnées des ports et de la liste ITF.
3. **Calibration** des seuils C01–C15, des poids et des seuils d'alerte (§5.1).
4. **Données à ajouter** pour lever les ⛔ : trait de côte (C03 exact, C07 à terre, C11, D4),
   carte de couverture AIS (C06).

## 7. Exposition BI

Toutes les tables sont dans le schéma `analytics` de la base `ais` (PostgreSQL), recalculées
toutes les 5 min par le DAG Airflow `ais_transformations` (`dbt run` puis `dbt test`).

- **Frontend** : l'onglet **Analytique** les consomme via l'API `/api/v1/analytics/*`
  (lecture seule) et se rafraîchit chaque minute.
- **Autres outils BI** : Grafana peut s'y connecter comme source PostgreSQL ; le profil dbt
  `snowflake` permet de les produire dans Snowflake.
