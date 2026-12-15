# Runbook local

## Démarrage

```bash
docker compose up --build -d
```

## Logs

```bash
docker compose logs -f ingestion
docker compose logs -f hot-state
docker compose logs -f api
```

## État

```bash
curl http://localhost:8000/health/live
curl http://localhost:8000/health/ready
curl http://localhost:5173/api/v1/kpis    # via le proxy : l'API refuse les appels sans son jeton
```

## Reset

```bash
docker compose down -v
docker compose up --build -d
```
