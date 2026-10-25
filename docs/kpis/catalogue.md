# Catalogue KPI

| KPI | Formule / définition | Source |
|---|---|---|
| Active vessels | MMSI observé dans les 15 dernières min | `vessel_current` |
| Avg speed | moyenne SOG sur actifs | `vessel_current` |
| Vessel by zone | point dans polygone de zone | position + GeoJSON |
| Destination coverage | navires actifs avec destination non nulle | `vessel_current` |
| Freshness | `now - max(observed_at)` | `vessel_current` |
| Ingestion latency | `ingested_at - observed_at` | `fct_vessel_position` |
| Port traffic | nombre de passages dans geofence port | future zone events |
| Anomaly rate | anomalies / navires actifs | future ML |
