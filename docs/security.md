# Sécurité

Décision et alternatives : [ADR-0007](adr/0007-securite-production.md). Cette page dit ce qui
est en place, comment le déployer et comment le vérifier.

## Modèle de menace

| Menace | Contre-mesure |
|---|---|
| Accès direct aux bases, au bus ou aux interfaces d'admin depuis le réseau | Un seul port publié (le proxy web) ; réseaux Docker séparés ; `backend` sans route vers Internet |
| Mots de passe par défaut, secrets dans Git | Aucun défaut : Compose refuse de démarrer sans chaque secret (`${VAR:?}`) ; `.env` hors Git ; gitleaks en CI |
| Utilisateur non autorisé sur le site | Authentification du proxy (htpasswd, SHA-512) ; TLS devant le proxy en production |
| Contournement du proxy pour appeler l'API | Jeton interne `X-Internal-Token` ajouté par le proxy, exigé par l'API (comparaison à temps constant) |
| Détournement du WebSocket depuis un autre site (CSWSH) | Vérification de l'`Origin` ; plafond de connexions ; messages entrants de plus de 1 Ko refusés |
| Abus et déni de service | `limit_req` 20 req/s par IP (rafale 40, réponse 429), `limit_conn` 40, corps limité à 16 Ko, `statement_timeout` 30 s pour l'API |
| Écriture en base via une faille de l'API | Rôle `ais_api` en lecture seule (`default_transaction_read_only`, `SELECT` seul sur `serving`, `analytics`, `ml`) |
| Vol d'identifiants d'un service qui donne tout | Un compte MinIO par écrivain (`ais-bronze` limité au préfixe `bronze/`, `ais-pipeline` limité au bucket `ais`), plus `ais-reader` en lecture seule pour `make duckdb-ui` ; le root MinIO ne sert qu'à `minio-init` |
| Modèle remplacé dans le stockage (pickle joblib, exécution de code) | SHA-256 enregistré à l'entraînement, épinglé dans `.env`, vérifié **avant** désérialisation ; `torch.load(weights_only=True)` |
| Données d'entraînement altérées en transit | Archives DMA en HTTPS (le HTTP est refusé) ; CRC et somme SHA-256 de chaque archive |
| Bombe de décompression | Tailles déclarées du ZIP vérifiées avant décompression (40 Go max, ratio 100 max) |
| XSS, clickjacking, fuite de référent | CSP stricte (`script-src 'self'`), `X-Frame-Options DENY`, `nosniff`, `Referrer-Policy no-referrer`, liens des listes de sanctions limités à `https:` |
| Dépendance vulnérable | `pip-audit`, `npm audit`, Trivy sur l'image, mises à jour de sécurité Debian dans chaque build |
| Injection SQL | Requêtes paramétrées ; identifiants SQL en liste blanche ; bandit en CI |

## Ce que voit le réseau

```
Internet ──TLS── (répartiteur ou reverse proxy de l'hôte) ──► web:8080 (nginx, seul port publié)
                                                             │  /api/*, /ws/ais  + X-Internal-Token
                                                             ▼
                                         réseau edge ───► api:8000
                                                             │
réseau backend (internal: pas d'Internet) : postgres, redis, kafka, minio, mlflow, open-meteo,
                                            hot-state, bronze-writer, workers Airflow
réseau egress : ingestion (AISStream), Airflow (DMA, listes), open-meteo-sync (fichiers météo)
réseau admin  : Airflow, MLflow, Prometheus, Grafana : publiés sur 127.0.0.1 en dev seulement ;
                en production, accès par VPN ou tunnel SSH
```

Kafka est en `SASL_PLAINTEXT` : authentifié, mais non chiffré, sur un réseau interne. Pour un
déploiement multi-hôtes, passer en `SASL_SSL` (même code client : `KAFKA_SECURITY_PROTOCOL`).

## Déployer

1. `cp .env.example .env`, puis retirer la ligne `COMPOSE_FILE` (le fichier `compose.dev.yml`
   publie les interfaces d'admin sur 127.0.0.1) et poser `APP_ENV=production`,
   `CORS_ORIGINS=https://<site>`, `WEB_AUTH_REALM=AIS`, `DMA_REQUIRE_MODEL_DIGEST=true`,
   `GF_COOKIE_SECURE=true`.
2. `python scripts/generate_env_secrets.py --web-user <login>` : remplit chaque secret vide
   (aléatoire, 256 bits), met le `.env` en mode 600 et crée `secrets/htpasswd`. Le mot de passe
   du login est affiché une seule fois.
3. Épingler les modèles : `DMA_*_VERSION` et `DMA_*_SHA256` (affichés par
   `python -m services.dma_pipeline.src.ais_dma.cli models`).
4. Mettre TLS devant le port du proxy (`WEB_BIND`), puis `docker compose up -d`.

Au démarrage en production, l'API refuse de démarrer si le jeton interne fait moins de
32 caractères, si une origine CORS n'est pas en https ou si la base garde le mot de passe de
développement. Elle masque aussi `/docs`, `/redoc` et `/openapi.json`.

## Rotation

`python scripts/generate_env_secrets.py --rotate`, puis `docker compose up -d` :

- **Postgres `ais` et `ais_api`** : le service `db-roles` repose les mots de passe à chaque
  démarrage. Mettre à jour `DATABASE_URL` dans `.env`.
- **MinIO** : `minio-init` recrée les comptes avec les nouveaux mots de passe.
- **Base Airflow** : `docker compose exec airflow-db psql -U airflow -c "ALTER ROLE airflow PASSWORD '<nouveau>'"`
  **avant** le redémarrage.
- **Grafana** : le mot de passe admin n'est lu qu'à la création du volume ; ensuite
  `docker compose exec grafana grafana cli admin reset-admin-password <nouveau>`.
- **MLflow** : l'admin est créé au premier démarrage ; ensuite, changer le mot de passe dans
  MLflow (API `users/update-password`) puis dans `.env`.

## Vérifier

Contrôles en CI (`.gitlab-ci.yml`, stage `security`) : `secrets-scan` (gitleaks sur tout
l'historique), `python-sast` (bandit, sévérité et confiance moyennes ou plus),
`python-dependencies` (pip-audit), `npm-audit`, `compose-policy` (Compose refuse de démarrer sans
secrets ; un seul port publié), et Trivy dans `docker-build-api` (CVE HIGH/CRITICAL corrigeables).

Contrôles à la main sur une stack démarrée :

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://<site>/                 # 401 sans login
curl -s -o /dev/null -w "%{http_code}\n" -X POST -u u:p https://<site>/api/v1/kpis   # 403
curl -sI -u u:p https://<site>/ | grep -i content-security-policy
docker compose exec redis redis-cli ping                                # NOAUTH (sans mot de passe)
```

## Limites connues

- Authentification simple (htpasswd) : pas de SSO ni de rôles. Pour plusieurs équipes, mettre
  un fournisseur OIDC devant le proxy (oauth2-proxy) ; l'API reste derrière le jeton interne.
- Chiffrement au repos : à la charge de l'hôte (disque chiffré) ; MinIO sans KMS.
- Kafka et Postgres ne chiffrent pas le trafic interne (réseau Docker isolé, un seul hôte).
