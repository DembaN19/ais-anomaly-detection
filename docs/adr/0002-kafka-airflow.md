# ADR-0002 — Kafka pour les événements, Airflow pour l'orchestration

Kafka est la colonne vertébrale des événements continus.
Airflow orchestre les traitements planifiés et les contrôles.

Créer un DAG Airflow par événement AIS est explicitement interdit.
