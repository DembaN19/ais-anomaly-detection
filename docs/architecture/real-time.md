# Architecture temps réel

## Latence cible

Objectif de travail : p95 < 15 secondes entre `observed_at` et réception frontend.

## Chaîne

```text
AIS
 ↓
Python
 ↓
Kafka
 ↓
hot-state
 ↓
PostgreSQL
 ↓
Redis Pub/Sub
 ↓
FastAPI WebSocket
 ↓
React
```

## Pourquoi Redis

Le store courant est durable, mais un bus léger est utile pour fan-out vers plusieurs instances FastAPI. Quand la plateforme sera multi-région ou très volumique, remplacer Redis Pub/Sub par une solution de streaming/fan-out adaptée sans changer le contrat frontend.

## At-least-once

Le consumer ne commit son offset Kafka qu'après succès du serving et du fan-out. PostgreSQL déduplique par `event_id`.
