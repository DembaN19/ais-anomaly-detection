# Résilience et reprise

## Kafka

- réplication > 1 en production ;
- rétention suffisamment longue pour replay ;
- DLQ pour poison messages ;
- alerting sur consumer lag.

## PostgreSQL

- sauvegardes automatiques ;
- PITR en production ;
- réplica de lecture pour analyses lourdes ;
- migrations idempotentes.

## Lake

Les Parquet sont append-only. Après incident, la Silver déduplique sur `event_id`.

## API

Stateless : plusieurs replicas peuvent être déployés derrière un reverse proxy.

## Frontend

Stateless, servi par CDN/Nginx en production.
