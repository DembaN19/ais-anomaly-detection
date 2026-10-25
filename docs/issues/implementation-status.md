# Implementation status

| Area | Status |
|---|---|
| Cadrage/KPI/géographie | Implemented + validation métier remaining |
| AIS contract | Implemented v1.0 |
| Python ingestion | Implemented with fixture provider + Kafka |
| Kafka | Implemented local single broker; production replication required |
| Hot state | Implemented PostgreSQL/PostGIS + Redis fan-out |
| Bronze | Implemented Parquet local/S3/HDFS adapters; dedupe downstream |
| Silver | Implemented dbt clean/dedupe layer |
| Analytics | Implemented vessel + traffic marts |
| API | Implemented REST + WebSocket |
| React | Implemented live map + KPIs + vessel panel |
| ML ETA | Baseline library implemented; no production training |
| Anomalies | Rule-based baseline implemented |
| Traffic forecast | Moving-average baseline implemented |
| Spark | Optional reference implementation |
| CI/CD | GitLab pipeline included |
| Monitoring | Prometheus/Grafana + application metrics |
| Security | Local secrets env; production controls documented |
| Production HA | Documentation/scaffolding only; infra-specific work remains |
