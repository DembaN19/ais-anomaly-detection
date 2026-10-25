# ADR-0004 — Stockage interchangeable

Le code métier dépend d'une abstraction `DurableStore`, avec implémentations local, S3-compatible et HDFS. dbt gère le backend analytique via ses adapters et profils.
