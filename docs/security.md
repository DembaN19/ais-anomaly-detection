# Sécurité

## Local

`.env` est acceptable pour le POC et est ignoré par Git.

## Production

- Vault / cloud secret manager ;
- rotation des credentials ;
- comptes séparés ingestion/API/dbt ;
- permissions minimales ;
- chiffrement en transit et au repos ;
- CORS explicite ;
- JWT/OIDC ;
- logs d'audit pour les fonctions sensibles.

Ne jamais committer les clés de provider AIS ou Snowflake.
