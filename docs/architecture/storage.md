# Stratégie de stockage

## Hot store

PostgreSQL/PostGIS :
- `serving.vessel_current` : une ligne par MMSI ;
- `serving.vessel_position_events` : événements historiques récents et traçabilité.

## Durable

Format : Parquet avec compression ZSTD. Partitionnement : `year/month/day/hour`.

Ne pas partitionner par MMSI : cardinalité trop élevée et petites partitions.

## Local

`storage/local_parquet.py`.

## S3-compatible

`storage/s3_parquet.py` avec le groupe `.[cloud]`.

## HDFS

`storage/hdfs_parquet.py`, activé uniquement sur une machine possédant les bibliothèques Hadoop natives requises par PyArrow.

## Snowflake

Le mode cloud recommandé est d'utiliser Snowflake comme plateforme analytique et `dbt-snowflake` pour RAW/SILVER/MARTS, tout en gardant PostgreSQL/PostGIS pour le serving temps réel si la latence carte est prioritaire.

Le profil dbt `snowflake` est déjà fourni.
