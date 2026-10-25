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
