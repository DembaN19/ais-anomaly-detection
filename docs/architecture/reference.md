# Architecture de référence

## Couches

### Source
Fournisseur AIS réel ou fixture de démonstration.

### Ingestion
Python : normalisation, validation, backoff et publication Kafka.

### Streaming
Kafka + consumers spécialisés.

### Serving
PostgreSQL/PostGIS pour l'état courant.

### Data lake / warehouse
Parquet local/S3/HDFS ou Snowflake selon l'environnement.

### Analytics
dbt : staging → intermediate → marts.

### Orchestration
Airflow : transformations, qualité, feature engineering et jobs ML.

### Application
FastAPI REST/WebSocket + React TypeScript/MapLibre.

## Non-responsabilités

- React ne lit pas le data lake directement.
- Airflow ne remplace pas Kafka.
- dbt ne doit pas recevoir la responsabilité de distribuer les événements temps réel à l'UI.
- Les providers AIS ne doivent pas contaminer le domaine.
