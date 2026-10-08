# ADR-0001 — Hot store distinct du stockage analytique

## Décision

PostgreSQL/PostGIS pour l'état courant ; Parquet/HDFS/Snowflake pour l'historique analytique.

## Motif

La carte exige de faibles temps de réponse et l'historique demande des scans volumineux et reproductibles.
