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

Non vérifié : comportement sur des volumes réels (tables recalculées en entier toutes les
5 min ; à passer en incrémental si le volume augmente) et compatibilité Snowflake (macros
prévues, non exécutées).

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
toutes les 5 min par le DAG Airflow `ais_transformations`. Grafana peut s'y connecter comme
source PostgreSQL ; le profil dbt `snowflake` permet de les produire dans Snowflake.
